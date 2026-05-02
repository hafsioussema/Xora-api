import structlog
import asyncio
from datetime import datetime, timezone
from typing import Dict, Any, List
from motor.motor_asyncio import AsyncIOMotorDatabase
from bson import ObjectId

from app.repositories.market_data_repo import MarketDataRepository

logger = structlog.get_logger(__name__)

INITIAL_BALANCE = 10000.0  # $10k USDT

class SandboxService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.collection = db["sandbox_portfolios"]
        self.market_repo = MarketDataRepository(db)

    async def get_portfolio(self, user_id: str = "default") -> Dict[str, Any]:
        """Get or create the sandbox portfolio."""
        try:
            portfolio = await self.collection.find_one({"user_id": user_id})
            
            if not portfolio:
                # Initialize new portfolio
                portfolio = {
                    "user_id": user_id,
                    "usdt_balance": INITIAL_BALANCE,
                    "positions": {},  # { "HBAR": { "amount": 1000, "avg_price": 0.08 } }
                    "trades": [],
                    "created_at": datetime.now(timezone.utc),
                    "updated_at": datetime.now(timezone.utc)
                }
                await self.collection.insert_one(portfolio)
                logger.info(f" Created sandbox portfolio for {user_id} with ${INITIAL_BALANCE}")

            # Calculate current value
            total_value = portfolio["usdt_balance"]
            positions_value = 0.0
            
            # Update current prices for held assets
            current_positions = {}
            for symbol, data in portfolio["positions"].items():
                amount = data["amount"]
                if amount > 0:
                    current_price = await self._get_current_price(symbol)
                    value = amount * current_price
                    positions_value += value
                    
                    # DNA: Add PnL info
                    avg_price = data.get("avg_price", 0)
                    pnl = (current_price - avg_price) * amount if avg_price > 0 else 0
                    pnl_pct = ((current_price - avg_price) / avg_price) * 100 if avg_price > 0 else 0
                    
                    current_positions[symbol] = {
                        **data,
                        "current_price": current_price,
                        "current_value": round(value, 2),
                        "pnl": round(pnl, 2),
                        "pnl_pct": round(pnl_pct, 2)
                    }

            return {
                "usdt_balance": round(portfolio["usdt_balance"], 2),
                "positions_value": round(positions_value, 2),
                "total_value": round(total_value + positions_value, 2),
                "positions": current_positions,
                "trades": portfolio.get("trades", [])[-10:]  # Last 10 trades
            }
        except Exception as e:
            logger.error(f"Error fetching portfolio: {e}")
    async def get_orders(self, user_id: str = "default", limit: int = 100, symbol: str | None = None, sort_by: str = "created_at", sort_dir: str = "desc") -> Dict[str, Any]:
        """Get sandbox order history for user."""
        try:
            portfolio = await self.get_portfolio(user_id)
            trades = portfolio.get("trades", [])
            
            # Filter by symbol if provided
            if symbol:
                trades = [t for t in trades if t.get("symbol") == symbol]
                
            # Default sorting in the model is by timestamp asc, let's sort properly
            # sort_by and sort_dir matching
            reverse = (sort_dir == "desc")
            if sort_by == "created_at" or sort_by == "timestamp":
                trades.sort(key=lambda x: x.get("timestamp", ""), reverse=reverse)
            
            # Pagination
            paginated_trades = trades[:limit]
            
            # Map 'trades' to 'orders' format expected by frontend
            formatted_orders = []
            for t in paginated_trades:
                formatted_orders.append({
                    "id": str(ObjectId()),  # generate a mock ID for frontend
                    "symbol": t.get("symbol"),
                    "side": t.get("action", "").upper(),
                    "type": "MARKET",
                    "status": "FILLED",
                    "quantity": t.get("amount", 0),
                    "price": t.get("price", 0),
                    "value": t.get("cost", t.get("revenue", 0)),
                    "created_at": str(t.get("timestamp", datetime.now(timezone.utc)))
                })
                
            return {
                "items": formatted_orders,
                "total": len(trades),
                "limit": limit
            }
        except Exception as e:
            logger.error(f"Error fetching orders: {e}")
            return {"items": [], "total": 0, "limit": limit}

    async def execute_trade(self, symbol: str, action: str, amount: float, user_id: str = "default", current_price: float = None) -> Dict[str, Any]:
        """Execute a buy/sell trade in sandbox."""
        action = action.lower()
        portfolio = await self.get_portfolio(user_id)
        
        # Get real price from Repo
        # Symbol is like "HBAR/USDT"
        # We need to make sure we have data. If not, maybe fetch? 
        # For now, assume data collection is running.
        
        # If current_price is provided by frontend via WS, use it, else fallback
        price = current_price if current_price else await self._get_current_price(symbol)
        
        if price <= 0:
            return {"status": "error", "message": f"Could not fetch price for {symbol}. Ensure data collection is running."}
            
        cost = amount * price
        base_currency = symbol.split("/")[0] if "/" in symbol else symbol
        
        if action == "buy":
            if portfolio["usdt_balance"] < cost:
                return {"status": "error", "message": f"Insufficient funds: Have ${portfolio['usdt_balance']:.2f}, need ${cost:.2f}"}
            
            # Update State
            new_balance = portfolio["usdt_balance"] - cost
            
            # Update Position (Average Entry Price logic)
            current_pos = portfolio["positions"].get(base_currency, {"amount": 0, "avg_price": 0})
            current_amt = current_pos["amount"]
            current_avg = current_pos.get("avg_price", 0)
            
            new_amt = current_amt + amount
            new_avg = ((current_amt * current_avg) + (amount * price)) / new_amt
            
            update = {
                "$set": {
                    "usdt_balance": new_balance,
                    f"positions.{base_currency}": {"amount": new_amt, "avg_price": new_avg},
                    "updated_at": datetime.now(timezone.utc)
                },
                "$push": {
                    "trades": {
                        "symbol": symbol,
                        "action": "buy",
                        "amount": amount,
                        "price": price,
                        "cost": cost,
                        "timestamp": datetime.now(timezone.utc)
                    }
                }
            }
            
        elif action == "sell":
            current_pos = portfolio["positions"].get(base_currency, {"amount": 0})
            if current_pos["amount"] < amount:
                return {"status": "error", "message": f"Insufficient assets: Have {current_pos['amount']} {base_currency}"}
            
            new_balance = portfolio["usdt_balance"] + cost
            new_amt = current_pos["amount"] - amount
            
            # If sold all, remove key, else update
            pos_update = {"amount": new_amt, "avg_price": current_pos.get("avg_price", 0)}
            
            update = {
                "$set": {
                    "usdt_balance": new_balance,
                    f"positions.{base_currency}": pos_update,
                    "updated_at": datetime.now(timezone.utc)
                },
                "$push": {
                    "trades": {
                        "symbol": symbol,
                        "action": "sell",
                        "amount": amount,
                        "price": price,
                        "revenue": cost,
                        "pnl": (price - current_pos.get("avg_price", 0)) * amount,
                        "timestamp": datetime.now(timezone.utc)
                    }
                }
            }
        else:
            return {"status": "error", "message": "Invalid action. Use 'buy' or 'sell'"}

        async with await self.db.client.start_session() as session:
            async with session.start_transaction():
                await self.collection.update_one({"user_id": user_id}, update, session=session)
                if signal_id and trade_id:
                    await self.db["strategy_signals"].update_one(
                        {"signal_id": signal_id, "user_id": user_id},
                        {"$set": {"trade_id": trade_id}},
                        session=session,
                    )
        
        return {
            "status": "success",
            "action": action,
            "symbol": symbol,
            "amount": amount,
            "price": price,
            "total_value": cost
        }

    async def reset_portfolio(self, user_id: str = "default"):
        """Reset sandbox to initial state."""
        await self.collection.delete_one({"user_id": user_id})
        return await self.get_portfolio(user_id)

    async def _get_current_price(self, symbol: str) -> float:
        """Helper to get current price from stored market data."""
        # Use simple HBAR/USDT usually
        # If symbol is just HBAR, append /USDT
        if "/" not in symbol:
            symbol = f"{symbol}/USDT"
            
        candle = await self.market_repo.get_latest(symbol)
        if candle:
            return float(candle["close"])
        return 0.0
