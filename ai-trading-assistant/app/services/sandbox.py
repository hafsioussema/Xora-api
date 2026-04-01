import logging
import asyncio
import time
from datetime import datetime, timezone
from typing import Dict, Any, List
from uuid import uuid4
from motor.motor_asyncio import AsyncIOMotorDatabase
from bson import ObjectId

from app.repositories.market_data_repo import MarketDataRepository

logger = logging.getLogger(__name__)

INITIAL_BALANCE = 10000.0  # $10k USDT
DEFAULT_FEE_BPS = 10.0
DEFAULT_SLIPPAGE_BPS = 5.0
DEFAULT_SPREAD_BPS = 2.0
MAX_SIMULATED_LATENCY_MS = 30000
PRICE_LOOKUP_CACHE_TTL_SECONDS = 2.0
PRICE_LOOKUP_CONCURRENCY = 8

class SandboxService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.collection = db["sandbox_portfolios"]
        self.trade_history_collection = db["sandbox_trade_history"]
        self.order_history_collection = db["sandbox_order_history"]
        self.market_repo = MarketDataRepository(db)
        self.price_lookup_cache_ttl_seconds = PRICE_LOOKUP_CACHE_TTL_SECONDS
        self.price_lookup_concurrency = PRICE_LOOKUP_CONCURRENCY
        self._current_price_cache: dict[str, tuple[float, float]] = {}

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
                    "trade_summary": {"count": 0, "last_trade": None},
                    "order_summary": {"count": 0, "last_order": None},
                    "created_at": datetime.now(timezone.utc),
                    "updated_at": datetime.now(timezone.utc)
                }
                await self.collection.insert_one(portfolio)
                logger.info(f"🆕 Created sandbox portfolio for {user_id} with ${INITIAL_BALANCE}")
            
            # Auto-reset if balance is 0 or negative (user got stuck)
            usdt_balance = float(portfolio.get("usdt_balance", 0) or 0)
            if usdt_balance <= 0 and not portfolio.get("positions"):
                logger.warning(f"🔄 Auto-resetting sandbox for {user_id} (balance was {usdt_balance})")
                await self.reset_portfolio(user_id)
                portfolio = await self.collection.find_one({"user_id": user_id})
                usdt_balance = float(portfolio.get("usdt_balance", INITIAL_BALANCE) or INITIAL_BALANCE)

            # Calculate current value
            total_value = usdt_balance
            positions_value = 0.0
            
            current_positions = {}
            position_items = [
                (symbol, data)
                for symbol, data in portfolio["positions"].items()
                if float(data.get("amount", 0) or 0) > 0
            ]

            current_prices: dict[str, float] = {}
            if position_items:
                concurrency = min(self.price_lookup_concurrency, len(position_items))
                semaphore = asyncio.Semaphore(concurrency)

                async def _fetch_price(symbol: str) -> tuple[str, float]:
                    async with semaphore:
                        return symbol, await self._get_current_price_cached(symbol)

                fetched_prices = await asyncio.gather(
                    *(_fetch_price(symbol) for symbol, _data in position_items)
                )
                current_prices = {symbol: price for symbol, price in fetched_prices}

            for symbol, data in position_items:
                amount = float(data.get("amount", 0) or 0)
                current_price = current_prices.get(symbol, 0.0)
                value = amount * current_price
                positions_value += value

                avg_price = float(data.get("avg_price", 0) or 0)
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
                "usdt_balance": round(usdt_balance, 2),
                "positions_value": round(positions_value, 2),
                "total_value": round(total_value + positions_value, 2),
                "positions": current_positions,
                "trade_summary": self._normalize_history_summary(portfolio, "trade_summary", "trades", "last_trade"),
                "order_summary": self._normalize_history_summary(portfolio, "order_summary", "orders", "last_order"),
                "trades": self._normalize_history_summary(portfolio, "trade_summary", "trades", "last_trade"),
                "orders": self._normalize_history_summary(portfolio, "order_summary", "orders", "last_order"),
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

    @staticmethod
    def _build_order_payload(
        order_id: str,
        symbol: str,
        action: str,
        amount: float,
        user_id: str,
        price: float | None,
        status: str,
        now: datetime,
        strategy_id: str | None = None,
        signal_id: str | None = None,
        reject_reason: str | None = None,
        trade_id: str | None = None,
        requested_amount: float | None = None,
        filled_amount: float | None = None,
        remaining_amount: float | None = None,
        execution: Dict[str, Any] | None = None,
        state_transitions: List[Dict[str, Any]] | None = None,
    ) -> Dict[str, Any]:
        events = state_transitions or [{"status": "pending", "at": now}, {"status": status, "at": now}]

        order: Dict[str, Any] = {
            "order_id": order_id,
            "user_id": user_id,
            "symbol": symbol,
            "side": action,
            "amount": float(amount),
            "requested_amount": float(requested_amount if requested_amount is not None else amount),
            "filled_amount": float(filled_amount if filled_amount is not None else amount),
            "remaining_amount": float(remaining_amount if remaining_amount is not None else 0.0),
            "price": float(price) if price is not None else None,
            "status": status,
            "state_transitions": events,
            "created_at": now,
            "updated_at": now,
        }
        if strategy_id:
            order["strategy_id"] = strategy_id
        if signal_id:
            order["signal_id"] = signal_id
        if reject_reason:
            order["reject_reason"] = reject_reason
        if trade_id:
            order["trade_id"] = trade_id
        if execution:
            order["execution"] = execution
        return order

    @staticmethod
    def _history_snapshot(record: Dict[str, Any], kind: str) -> Dict[str, Any]:
        if kind == "trade":
            return {
                "trade_id": record.get("trade_id"),
                "order_id": record.get("order_id"),
                "symbol": record.get("symbol"),
                "side": record.get("side") or record.get("action"),
                "status": record.get("status"),
                "amount": record.get("amount"),
                "filled_amount": record.get("filled_amount"),
                "price": record.get("price"),
                "fee_paid": record.get("fee_paid"),
                "timestamp": record.get("timestamp"),
            }
        return {
            "order_id": record.get("order_id"),
            "trade_id": record.get("trade_id"),
            "symbol": record.get("symbol"),
            "side": record.get("side"),
            "status": record.get("status"),
            "amount": record.get("amount"),
            "filled_amount": record.get("filled_amount"),
            "remaining_amount": record.get("remaining_amount"),
            "price": record.get("price"),
            "reject_reason": record.get("reject_reason"),
            "created_at": record.get("created_at"),
            "updated_at": record.get("updated_at"),
        }

    @staticmethod
    def _normalize_history_summary(
        portfolio: Dict[str, Any],
        summary_key: str,
        legacy_key: str,
        last_item_key: str,
    ) -> Dict[str, Any]:
        summary = portfolio.get(summary_key)
        if isinstance(summary, dict):
            return summary

        legacy_items = portfolio.get(legacy_key, [])
        if not isinstance(legacy_items, list):
            legacy_items = []
        last_item = legacy_items[-1] if legacy_items else None
        return {
            "count": len(legacy_items),
            last_item_key: last_item,
        }

    async def _record_history_summary(
        self,
        *,
        user_id: str,
        summary_key: str,
        last_item_key: str,
        record: Dict[str, Any],
        collection,
        session=None,
    ) -> None:
        snapshot = self._history_snapshot(record, "trade" if summary_key == "trade_summary" else "order")
        await collection.insert_one(record, session=session)
        await self.collection.update_one(
            {"user_id": user_id},
            {
                "$inc": {f"{summary_key}.count": 1},
                "$set": {
                    f"{summary_key}.{last_item_key}": snapshot,
                    "updated_at": datetime.now(timezone.utc),
                },
            },
            session=session
        )

    async def _fetch_history_items(
        self,
        collection,
        query: Dict[str, Any],
        sort_by: str,
        sort_dir: str,
        limit: int,
    ) -> List[Dict[str, Any]]:
        cursor_factory = getattr(collection, "find", None)
        if callable(cursor_factory):
            cursor = cursor_factory(query)
            sort_value = -1 if sort_dir.lower() != "asc" else 1
            if hasattr(cursor, "sort"):
                cursor = cursor.sort(sort_by, sort_value)
            if hasattr(cursor, "limit"):
                cursor = cursor.limit(limit)
            if hasattr(cursor, "to_list"):
                return await cursor.to_list(length=limit)
            if isinstance(cursor, list):
                return cursor
            return list(cursor)
        return []

    @staticmethod
    def _sanitize_latency_ms(simulate_latency_ms: int | None) -> int:
        if simulate_latency_ms is None:
            return 0
        return max(0, min(int(simulate_latency_ms), MAX_SIMULATED_LATENCY_MS))

    @staticmethod
    def _sanitize_bps(value: float | None, default: float) -> float:
        if value is None:
            return default
        return max(0.0, float(value))

    @staticmethod
    def _compute_fill_price(action: str, market_price: float, slippage_bps: float, spread_bps: float) -> float:
        impact_bps = slippage_bps + (spread_bps / 2.0)
        if action == "buy":
            return market_price * (1.0 + impact_bps / 10000.0)
        return market_price * (1.0 - impact_bps / 10000.0)

    @staticmethod
    def _compute_initial_fill(
        requested_amount: float,
        allow_partial: bool,
        partial_fill_ratio: float | None,
    ) -> tuple[float, str]:
        if not allow_partial:
            return requested_amount, "filled"
        ratio = float(partial_fill_ratio if partial_fill_ratio is not None else 0.6)
        ratio = max(0.05, min(ratio, 1.0))
        filled = requested_amount * ratio
        if filled >= requested_amount - 1e-12:
            return requested_amount, "filled"
        return filled, "partial"

    async def _record_rejected_order(
        self,
        user_id: str,
        symbol: str,
        action: str,
        amount: float,
        message: str,
        current_price: float | None = None,
        strategy_id: str | None = None,
        signal_id: str | None = None,
    ) -> Dict[str, Any]:
        now = datetime.now(timezone.utc)
        order_id = f"ord_{uuid4().hex[:10]}"
        order = self._build_order_payload(
            order_id=order_id,
            symbol=symbol,
            action=action,
            amount=amount,
            user_id=user_id,
            price=current_price,
            status="rejected",
            now=now,
            strategy_id=strategy_id,
            signal_id=signal_id,
            reject_reason=message,
        )

        await self._record_history_summary(
            user_id=user_id,
            summary_key="order_summary",
            last_item_key="last_order",
            record=order,
            collection=self.order_history_collection,
        )

        return {
            "status": "error",
            "message": message,
            "order_id": order_id,
            "order_status": "rejected",
            "order": order,
        }

    async def execute_trade(
        self,
        symbol: str,
        action: str,
        amount: float,
        user_id: str = "default",
        current_price: float = None,
        strategy_id: str | None = None,
        signal_id: str | None = None,
        timeframe: str | None = None,
        fee_bps: float | None = None,
        slippage_bps: float | None = None,
        spread_bps: float | None = None,
        simulate_latency_ms: int | None = None,
        allow_partial: bool = False,
        partial_fill_ratio: float | None = None,
    ) -> Dict[str, Any]:
        """Execute a buy/sell trade in sandbox with order state transitions."""
        action = action.lower()
        requested_amount = float(amount)
        if requested_amount <= 0:
            return {
                "status": "error",
                "message": "Amount must be greater than 0",
            }

        fee_bps_value = self._sanitize_bps(fee_bps, DEFAULT_FEE_BPS)
        slippage_bps_value = self._sanitize_bps(slippage_bps, DEFAULT_SLIPPAGE_BPS)
        spread_bps_value = self._sanitize_bps(spread_bps, DEFAULT_SPREAD_BPS)
        latency_ms = self._sanitize_latency_ms(simulate_latency_ms)

        portfolio = await self.get_portfolio(user_id)
        
        # Get real price from Repo
        # Symbol is like "HBAR/USDT"
        # We need to make sure we have data. If not, maybe fetch? 
        # For now, assume data collection is running.
        
        # If current_price is provided by frontend via WS, use it, else fallback
        market_price = current_price if current_price else await self._get_current_price_cached(symbol)
        
        if market_price <= 0:
            return await self._record_rejected_order(
                user_id=user_id,
                symbol=symbol,
                action=action,
                amount=requested_amount,
                message=f"Could not fetch price for {symbol}. Ensure data collection is running.",
                current_price=current_price,
                strategy_id=strategy_id,
                signal_id=signal_id,
            )

        if latency_ms > 0:
            await asyncio.sleep(latency_ms / 1000.0)

        filled_amount, order_status = self._compute_initial_fill(
            requested_amount=requested_amount,
            allow_partial=allow_partial,
            partial_fill_ratio=partial_fill_ratio,
        )
        fill_price = self._compute_fill_price(
            action=action,
            market_price=market_price,
            slippage_bps=slippage_bps_value,
            spread_bps=spread_bps_value,
        )
        notional = filled_amount * fill_price
        fee_paid = notional * (fee_bps_value / 10000.0)
        remaining_amount = max(requested_amount - filled_amount, 0.0)

        execution = {
            "timeframe": timeframe,
            "market_price": market_price,
            "fill_price": fill_price,
            "notional": notional,
            "fee_bps": fee_bps_value,
            "fee_paid": fee_paid,
            "slippage_bps": slippage_bps_value,
            "spread_bps": spread_bps_value,
            "simulated_latency_ms": latency_ms,
        }

        now = datetime.now(timezone.utc)
        transitions: List[Dict[str, Any]] = [{"status": "pending", "at": now}]
        final_transition: Dict[str, Any] = {"status": order_status, "at": now}
        if order_status == "partial":
            final_transition["reason"] = "partial_fill"
        transitions.append(final_transition)
            
        cost = notional
        base_currency = symbol.split("/")[0] if "/" in symbol else symbol
        
        if action == "buy":
            total_cost = cost + fee_paid
            if portfolio["usdt_balance"] < total_cost:
                if not allow_partial:
                    return await self._record_rejected_order(
                        user_id=user_id,
                        symbol=symbol,
                        action=action,
                        amount=requested_amount,
                        message=f"Insufficient funds: Have ${portfolio['usdt_balance']:.2f}, need ${total_cost:.2f}",
                        current_price=market_price,
                        strategy_id=strategy_id,
                        signal_id=signal_id,
                    )

                affordable_qty = portfolio["usdt_balance"] / (fill_price * (1 + fee_bps_value / 10000.0))
                filled_amount = max(0.0, min(filled_amount, affordable_qty))
                remaining_amount = max(requested_amount - filled_amount, 0.0)
                if filled_amount <= 1e-9:
                    return await self._record_rejected_order(
                        user_id=user_id,
                        symbol=symbol,
                        action=action,
                        amount=requested_amount,
                        message=f"Insufficient funds: Have ${portfolio['usdt_balance']:.2f}, need ${total_cost:.2f}",
                        current_price=market_price,
                        strategy_id=strategy_id,
                        signal_id=signal_id,
                    )
                order_status = "partial"
                transitions[-1] = {"status": "partial", "at": now, "reason": "insufficient_funds_partial_fill"}
                notional = filled_amount * fill_price
                fee_paid = notional * (fee_bps_value / 10000.0)
                cost = notional
                total_cost = cost + fee_paid
                execution["notional"] = notional
                execution["fee_paid"] = fee_paid

            if filled_amount <= 1e-9:
                return await self._record_rejected_order(
                    user_id=user_id,
                    symbol=symbol,
                    action=action,
                    amount=requested_amount,
                    message="Computed fill quantity is zero",
                    current_price=market_price,
                    strategy_id=strategy_id,
                    signal_id=signal_id,
                )
            
            # Update State
            new_balance = portfolio["usdt_balance"] - total_cost
            
            # Update Position (Average Entry Price logic)
            current_pos = portfolio["positions"].get(base_currency, {"amount": 0, "avg_price": 0, "lots": []})
            lots = self._normalize_position_lots(current_pos, symbol)
            lots.append({
                "lot_id": uuid4().hex[:10],
                "amount": filled_amount,
                "entry_price": fill_price,
                "entry_time": now,
                "strategy_id": strategy_id,
                "signal_id": signal_id,
            })
            position_payload = self._build_position_payload(lots)
            trade_id = f"sbx_{uuid4().hex[:10]}"
            trade_record = {
                "trade_id": trade_id,
                "order_id": None,
                "user_id": user_id,
                "symbol": symbol,
                "side": "buy",
                "action": "buy",
                "amount": filled_amount,
                "requested_amount": requested_amount,
                "remaining_amount": remaining_amount,
                "price": fill_price,
                "market_price": market_price,
                "cost": cost,
                "fee_paid": fee_paid,
                "net_cash_flow": -(cost + fee_paid),
                "status": order_status,
                "timestamp": now,
                "strategy_id": strategy_id,
                "signal_id": signal_id,
                "execution": execution,
            }
            
            update = {
                "$set": {
                    "usdt_balance": new_balance,
                    f"positions.{base_currency}": position_payload,
                    "updated_at": now,
                },
            }
             
        elif action == "sell":
            current_pos = portfolio["positions"].get(base_currency, {"amount": 0, "avg_price": 0, "lots": []})
            available_amount = float(current_pos.get("amount", 0) or 0)
            if available_amount <= 0:
                return await self._record_rejected_order(
                    user_id=user_id,
                    symbol=symbol,
                    action=action,
                    amount=requested_amount,
                    message=f"Insufficient assets: Have 0 {base_currency}",
                    current_price=market_price,
                    strategy_id=strategy_id,
                    signal_id=signal_id,
                )

            if available_amount < filled_amount:
                if not allow_partial:
                    return await self._record_rejected_order(
                        user_id=user_id,
                        symbol=symbol,
                        action=action,
                        amount=requested_amount,
                        message=f"Insufficient assets: Have {available_amount} {base_currency}",
                        current_price=market_price,
                        strategy_id=strategy_id,
                        signal_id=signal_id,
                    )
                filled_amount = available_amount
                remaining_amount = max(requested_amount - filled_amount, 0.0)
                notional = filled_amount * fill_price
                fee_paid = notional * (fee_bps_value / 10000.0)
                cost = notional
                order_status = "partial"
                transitions[-1] = {"status": "partial", "at": now, "reason": "insufficient_assets_partial_fill"}
                execution["notional"] = notional
                execution["fee_paid"] = fee_paid

            new_balance = portfolio["usdt_balance"] + max(cost - fee_paid, 0.0)
            lots = self._normalize_position_lots(current_pos, symbol)
            remaining_to_sell = filled_amount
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
                lot_pnl = (fill_price - float(lot.get("entry_price", 0) or 0)) * consumed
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
                return await self._record_rejected_order(
                    user_id=user_id,
                    symbol=symbol,
                    action=action,
                    amount=requested_amount,
                    message=f"Position lot mismatch for {base_currency}",
                    current_price=market_price,
                    strategy_id=strategy_id,
                    signal_id=signal_id,
                )

            pos_update = self._build_position_payload(remaining_lots)
            trade_id = f"sbx_{uuid4().hex[:10]}"
            trade_record = {
                "trade_id": trade_id,
                "order_id": None,
                "user_id": user_id,
                "symbol": symbol,
                "side": "sell",
                "action": "sell",
                "amount": filled_amount,
                "requested_amount": requested_amount,
                "remaining_amount": remaining_amount,
                "price": fill_price,
                "market_price": market_price,
                "revenue": cost,
                "fee_paid": fee_paid,
                "net_cash_flow": max(cost - fee_paid, 0.0),
                "pnl": realized_pnl - fee_paid,
                "status": order_status,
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
                "strategy_id": strategy_id,
                "signal_id": signal_id,
                "execution": execution,
            }
             
            update = {
                "$set": {
                    "usdt_balance": new_balance,
                    f"positions.{base_currency}": pos_update,
                    "updated_at": now,
                },
            }
        else:
            return await self._record_rejected_order(
                user_id=user_id,
                symbol=symbol,
                action=action,
                amount=requested_amount,
                message="Invalid action. Use 'buy' or 'sell'",
                current_price=market_price,
                strategy_id=strategy_id,
                signal_id=signal_id,
            )

        order_id = f"ord_{uuid4().hex[:10]}"
        order = self._build_order_payload(
            order_id=order_id,
            symbol=symbol,
            action=action,
            amount=filled_amount,
            user_id=user_id,
            price=fill_price,
            status=order_status,
            now=now,
            strategy_id=strategy_id,
            signal_id=signal_id,
            trade_id=trade_id,
            requested_amount=requested_amount,
            filled_amount=filled_amount,
            remaining_amount=remaining_amount,
            execution=execution,
            state_transitions=transitions,
        )

        async with await self.db.client.start_session() as session:
            async with session.start_transaction():
                await self.collection.update_one({"user_id": user_id}, update, session=session)
                await self._record_history_summary(
                    user_id=user_id,
                    summary_key="trade_summary",
                    last_item_key="last_trade",
                    record=trade_record | {"order_id": order_id},
                    collection=self.trade_history_collection,
                    session=session,
                )
                await self._record_history_summary(
                    user_id=user_id,
                    summary_key="order_summary",
                    last_item_key="last_order",
                    record=order | {"trade_id": trade_id},
                    collection=self.order_history_collection,
                    session=session,
                )
                if signal_id and trade_id:
                    await self.db["strategy_signals"].update_one(
                        {"signal_id": signal_id, "user_id": user_id},
                        {"$set": {"trade_id": trade_id}},
                        session=session,
                    )
        
        return {
            "status": "success",
            "order_id": order_id,
            "order_status": order_status,
            "action": action,
            "symbol": symbol,
            "amount": filled_amount,
            "requested_amount": requested_amount,
            "filled_amount": filled_amount,
            "remaining_amount": remaining_amount,
            "price": fill_price,
            "market_price": market_price,
            "total_value": cost,
            "fee_paid": fee_paid,
            "execution": execution,
            "trade_id": trade_id,
            "order": order,
        }

    async def get_balance(self, user_id: str = "default") -> Dict[str, Any]:
        """Return sandbox cash and equity summary."""
        portfolio = await self.get_portfolio(user_id)
        return {
            "status": "success",
            "usdt_balance": portfolio.get("usdt_balance", 0.0),
            "positions_value": portfolio.get("positions_value", 0.0),
            "total_value": portfolio.get("total_value", 0.0),
        }

    async def get_positions(self, user_id: str = "default") -> Dict[str, Any]:
        """Return open positions snapshot."""
        portfolio = await self.get_portfolio(user_id)
        positions = portfolio.get("positions", {})
        return {
            "status": "success",
            "count": len(positions),
            "positions": positions,
        }

    async def get_trades(
        self,
        user_id: str = "default",
        limit: int = 50,
        side: str | None = None,
        status: str | None = None,
        symbol: str | None = None,
        sort_by: str = "created_at",
        sort_dir: str = "desc",
        source: str = "orders",
    ) -> Dict[str, Any]:
        """Return latest sandbox history from dedicated collections."""
        history_collection = self.trade_history_collection if source == "trades" else self.order_history_collection
        rows = await self._fetch_history_items(
            history_collection,
            query={"user_id": user_id},
            sort_by=sort_by,
            sort_dir=sort_dir,
            limit=max(limit, 1),
        )

        if side:
            side_lower = side.lower()
            rows = [row for row in rows if str(row.get("side", row.get("action", ""))).lower() == side_lower]
        if status:
            status_lower = status.lower()
            rows = [row for row in rows if str(row.get("status", "")).lower() == status_lower]
        if symbol:
            symbol_upper = symbol.upper()
            rows = [row for row in rows if str(row.get("symbol", "")).upper() == symbol_upper]

        allowed_sort_keys = {"created_at", "updated_at", "price", "amount", "filled_amount"}
        sort_key = sort_by if sort_by in allowed_sort_keys else "created_at"
        reverse = sort_dir.lower() != "asc"
        rows = sorted(rows, key=lambda row: row.get(sort_key) or 0, reverse=reverse)
        rows = rows[:limit]

        if not rows:
            portfolio = await self.collection.find_one({"user_id": user_id}) or {}
            legacy_rows = portfolio.get("trades" if source == "trades" else "orders", [])
            if isinstance(legacy_rows, list):
                rows = legacy_rows[:limit]

        return {
            "status": "success",
            "count": len(rows),
            "items": rows,
            "source": source,
        }

    async def close_position(
        self,
        symbol: str,
        user_id: str = "default",
        current_price: float | None = None,
    ) -> Dict[str, Any]:
        """Close the full open quantity for a symbol using a market sell."""
        if "/" not in symbol:
            symbol = f"{symbol}/USDT"
        base_currency = symbol.split("/")[0]

        portfolio = await self.get_portfolio(user_id)
        position = portfolio.get("positions", {}).get(base_currency)
        amount = float((position or {}).get("amount", 0.0) or 0.0)
        if amount <= 0:
            return {
                "status": "error",
                "message": f"No open position for {base_currency}",
            }

        result = await self.execute_trade(
            symbol=symbol,
            action="sell",
            amount=amount,
            user_id=user_id,
            current_price=current_price,
        )
        if result.get("status") != "success":
            return result

        result["closed_position"] = True
        return result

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

    async def _get_current_price_cached(self, symbol: str) -> float:
        symbol = self._normalize_symbol(symbol)
        now = time.monotonic()
        cached = self._current_price_cache.get(symbol)
        if cached and cached[0] > now:
            return cached[1]

        current_price = await self._get_current_price(symbol)
        self._current_price_cache[symbol] = (
            now + self.price_lookup_cache_ttl_seconds,
            current_price,
        )
        return current_price

    @staticmethod
    def _normalize_symbol(symbol: str) -> str:
        if "/" not in symbol:
            return f"{symbol}/USDT"
        return symbol
