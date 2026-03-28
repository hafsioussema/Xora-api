import logging
from datetime import datetime, timezone
from typing import Dict, Any, List
from uuid import uuid4
from motor.motor_asyncio import AsyncIOMotorDatabase
from bson import ObjectId

from app.repositories.market_data_repo import MarketDataRepository

logger = logging.getLogger(__name__)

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
                logger.info(f"🆕 Created sandbox portfolio for {user_id} with ${INITIAL_BALANCE}")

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
            raise

    @staticmethod
    def _normalize_position_lots(position: Dict[str, Any], symbol: str) -> List[Dict[str, Any]]:
        lots = position.get("lots")
        if isinstance(lots, list) and lots:
            normalized: List[Dict[str, Any]] = []
            for lot in lots:
                if not isinstance(lot, dict):
                    continue
                qty = float(lot.get("amount", 0) or 0)
                entry_price = float(lot.get("entry_price", 0) or 0)
                if qty <= 0 or entry_price <= 0:
                    continue
                normalized.append({
                    "lot_id": lot.get("lot_id") or uuid4().hex[:10],
                    "amount": qty,
                    "entry_price": entry_price,
                    "entry_time": lot.get("entry_time") or datetime.now(timezone.utc),
                    "strategy_id": lot.get("strategy_id"),
                    "signal_id": lot.get("signal_id"),
                })
            if normalized:
                return normalized

        amount = float(position.get("amount", 0) or 0)
        avg_price = float(position.get("avg_price", 0) or 0)
        if amount <= 0 or avg_price <= 0:
            return []
        return [{
            "lot_id": uuid4().hex[:10],
            "amount": amount,
            "entry_price": avg_price,
            "entry_time": datetime.now(timezone.utc),
            "strategy_id": position.get("strategy_id"),
            "signal_id": position.get("signal_id"),
        }]

    @staticmethod
    def _build_position_payload(lots: List[Dict[str, Any]]) -> Dict[str, Any]:
        total_amount = sum(float(lot.get("amount", 0) or 0) for lot in lots)
        total_cost = sum((float(lot.get("amount", 0) or 0) * float(lot.get("entry_price", 0) or 0)) for lot in lots)
        avg_price = (total_cost / total_amount) if total_amount > 0 else 0.0
        strategy_ids = {str(lot.get("strategy_id")) for lot in lots if lot.get("strategy_id")}
        signal_ids = {str(lot.get("signal_id")) for lot in lots if lot.get("signal_id")}
        payload: Dict[str, Any] = {
            "amount": total_amount,
            "avg_price": avg_price,
            "lots": lots,
        }
        if len(strategy_ids) == 1:
            payload["strategy_id"] = next(iter(strategy_ids))
        if len(signal_ids) == 1:
            payload["signal_id"] = next(iter(signal_ids))
        return payload

    async def execute_trade(
        self,
        symbol: str,
        action: str,
        amount: float,
        user_id: str = "default",
        current_price: float = None,
        strategy_id: str | None = None,
        signal_id: str | None = None,
    ) -> Dict[str, Any]:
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
            current_pos = portfolio["positions"].get(base_currency, {"amount": 0, "avg_price": 0, "lots": []})
            current_amt = current_pos["amount"]
            now = datetime.now(timezone.utc)
            lots = self._normalize_position_lots(current_pos, symbol)
            lots.append({
                "lot_id": uuid4().hex[:10],
                "amount": amount,
                "entry_price": price,
                "entry_time": now,
                "strategy_id": strategy_id,
                "signal_id": signal_id,
            })
            position_payload = self._build_position_payload(lots)
            trade_id = f"sbx_{uuid4().hex[:10]}"
            
            update = {
                "$set": {
                    "usdt_balance": new_balance,
                    f"positions.{base_currency}": position_payload,
                    "updated_at": now,
                },
                "$push": {
                    "trades": {
                        "trade_id": trade_id,
                        "symbol": symbol,
                        "action": "buy",
                        "amount": amount,
                        "price": price,
                        "cost": cost,
                        "timestamp": now,
                        "strategy_id": strategy_id,
                        "signal_id": signal_id,
                    }
                }
            }
             
        elif action == "sell":
            current_pos = portfolio["positions"].get(base_currency, {"amount": 0, "avg_price": 0, "lots": []})
            if current_pos["amount"] < amount:
                return {"status": "error", "message": f"Insufficient assets: Have {current_pos['amount']} {base_currency}"}
            
            new_balance = portfolio["usdt_balance"] + cost
            now = datetime.now(timezone.utc)
            lots = self._normalize_position_lots(current_pos, symbol)
            remaining_to_sell = amount
            remaining_lots: List[Dict[str, Any]] = []
            strategy_allocations: Dict[str, Dict[str, Any]] = {}
            realized_pnl = 0.0

            for lot in lots:
                lot_amount = float(lot.get("amount", 0) or 0)
                if lot_amount <= 0:
                    continue
                if remaining_to_sell <= 0:
                    remaining_lots.append(lot)
                    continue
                consumed = min(lot_amount, remaining_to_sell)
                remaining = lot_amount - consumed
                lot_pnl = (price - float(lot.get("entry_price", 0) or 0)) * consumed
                realized_pnl += lot_pnl
                strategy_ref = lot.get("strategy_id")
                if strategy_ref:
                    bucket = strategy_allocations.setdefault(str(strategy_ref), {
                        "strategy_id": str(strategy_ref),
                        "quantity": 0.0,
                        "realized_pnl": 0.0,
                        "signal_ids": [],
                    })
                    bucket["quantity"] += consumed
                    bucket["realized_pnl"] += lot_pnl
                    if lot.get("signal_id"):
                        bucket["signal_ids"].append(str(lot.get("signal_id")))
                if remaining > 0:
                    next_lot = dict(lot)
                    next_lot["amount"] = remaining
                    remaining_lots.append(next_lot)
                remaining_to_sell -= consumed

            if remaining_to_sell > 1e-9:
                return {"status": "error", "message": f"Position lot mismatch for {base_currency}"}

            pos_update = self._build_position_payload(remaining_lots)
            trade_id = f"sbx_{uuid4().hex[:10]}"
             
            update = {
                "$set": {
                    "usdt_balance": new_balance,
                    f"positions.{base_currency}": pos_update,
                    "updated_at": now,
                },
                "$push": {
                    "trades": {
                        "trade_id": trade_id,
                        "symbol": symbol,
                        "action": "sell",
                        "amount": amount,
                        "price": price,
                        "revenue": cost,
                        "pnl": realized_pnl,
                        "timestamp": now,
                        "strategy_allocations": [
                            {
                                **allocation,
                                "quantity": round(float(allocation["quantity"]), 8),
                                "realized_pnl": round(float(allocation["realized_pnl"]), 8),
                                "signal_ids": sorted(set(allocation["signal_ids"])),
                            }
                            for allocation in strategy_allocations.values()
                        ],
                    }
                }
            }
        else:
            return {"status": "error", "message": "Invalid action. Use 'buy' or 'sell'"}

        await self.collection.update_one({"user_id": user_id}, update)
        if signal_id and trade_id:
            await self.db["strategy_signals"].update_one(
                {"signal_id": signal_id, "user_id": user_id},
                {"$set": {"trade_id": trade_id}},
            )
        
        return {
            "status": "success",
            "action": action,
            "symbol": symbol,
            "amount": amount,
            "price": price,
            "total_value": cost,
            "trade_id": trade_id,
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
