"""Analytics and performance intelligence helpers for Epic 3."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from motor.motor_asyncio import AsyncIOMotorDatabase


class AnalyticsIntelligenceService:
    """Builds regime analytics, performance heatmaps, and weekly reports."""

    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.backtests = db["backtests"]
        self.weekly_reports = db["weekly_analytics_reports"]

    @staticmethod
    def _coerce_datetime(value: Any) -> datetime | None:
        if isinstance(value, datetime):
            return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        if isinstance(value, str):
            try:
                raw = value.replace("Z", "+00:00")
                parsed = datetime.fromisoformat(raw)
                return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
            except Exception as _exc:
                pass  # nosec - intentionally swallowed
                return None
        return None

    @staticmethod
    def _safe_float(value: Any, default: float = 0.0) -> float:
        try:
            return float(value)
        except Exception as _exc:
            pass  # nosec - intentionally swallowed
            return default

    @staticmethod
    def _classify_regime(backtest: dict) -> str:
        metrics = backtest.get("results") or {}
        sharpe = float(metrics.get("sharpe_ratio", 0.0) or 0.0)
        max_dd = float(metrics.get("max_drawdown_pct", 0.0) or 0.0)
        total_return = float(metrics.get("total_return_pct", 0.0) or 0.0)
        win_rate = float(metrics.get("win_rate", 0.0) or 0.0)

        if max_dd >= 20 or abs(total_return) >= 18:
            return "high_volatility"
        if sharpe >= 1.0 and win_rate >= 0.5 and total_return > 0:
            return "trending"
        if max_dd <= 8 and abs(total_return) <= 6:
            return "ranging"
        return "transitional"

    @staticmethod
    def _aggregate_numeric(rows: list[dict], key: str) -> float:
        if not rows:
            return 0.0
        return round(sum(float((row.get("results") or {}).get(key, 0.0) or 0.0) for row in rows) / len(rows), 4)

    async def _load_completed_backtests(
        self,
        user_id: str,
        symbol: str | None = None,
        timeframe: str | None = None,
        limit: int = 300,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[dict]:
        query: dict[str, Any] = {
            "user_id": user_id,
            "status": "completed",
        }
        if symbol:
            query["symbol"] = symbol
        if timeframe:
            query["timeframe"] = timeframe

        if start or end:
            created_at_query: dict[str, Any] = {}
            if start:
                created_at_query["$gte"] = start
            if end:
                created_at_query["$lte"] = end
            query["created_at"] = created_at_query

        cursor = self.backtests.find(query).sort("created_at", -1).limit(limit)
        return await cursor.to_list(length=limit)

    async def get_regime_comparison(
        self,
        user_id: str,
        symbol: str | None = None,
        timeframe: str | None = None,
        limit: int = 300,
    ) -> dict[str, Any]:
        rows = await self._load_completed_backtests(
            user_id=user_id,
            symbol=symbol,
            timeframe=timeframe,
            limit=limit,
        )

        buckets: dict[str, list[dict]] = defaultdict(list)
        for row in rows:
            buckets[self._classify_regime(row)].append(row)

        items: list[dict[str, Any]] = []
        for regime, regime_rows in buckets.items():
            items.append(
                {
                    "regime": regime,
                    "count": len(regime_rows),
                    "avg_total_return_pct": self._aggregate_numeric(regime_rows, "total_return_pct"),
                    "avg_sharpe_ratio": self._aggregate_numeric(regime_rows, "sharpe_ratio"),
                    "avg_sortino_ratio": self._aggregate_numeric(regime_rows, "sortino_ratio"),
                    "avg_win_rate": self._aggregate_numeric(regime_rows, "win_rate"),
                    "avg_profit_factor": self._aggregate_numeric(regime_rows, "profit_factor"),
                    "avg_max_drawdown_pct": self._aggregate_numeric(regime_rows, "max_drawdown_pct"),
                }
            )

        items.sort(key=lambda x: x["count"], reverse=True)
        return {
            "status": "ok",
            "count": len(items),
            "items": items,
        }

    def _build_heatmap_payload(self, rows: list[dict]) -> dict[str, Any]:
        hour_buckets: dict[int, dict[str, float]] = {h: {"pnl_sum": 0.0, "count": 0} for h in range(24)}
        day_buckets: dict[int, dict[str, float]] = {d: {"pnl_sum": 0.0, "count": 0} for d in range(7)}
        timeframe_buckets: dict[str, dict[str, float]] = defaultdict(lambda: {"pnl_sum": 0.0, "count": 0})
        asset_buckets: dict[str, dict[str, float]] = defaultdict(lambda: {"pnl_sum": 0.0, "count": 0})

        total_trades = 0

        for row in rows:
            timeframe = str(row.get("timeframe") or "unknown")
            symbol = str(row.get("symbol") or "unknown")
            trades = row.get("trades") or []

            for trade in trades:
                pnl_pct = self._safe_float(trade.get("pnl_pct"), 0.0)
                exit_dt = self._coerce_datetime(trade.get("exit_time"))
                entry_dt = self._coerce_datetime(trade.get("entry_time"))
                ts = exit_dt or entry_dt
                if ts is None:
                    continue

                hour = int(ts.hour)
                day = int(ts.weekday())

                hour_buckets[hour]["pnl_sum"] += pnl_pct
                hour_buckets[hour]["count"] += 1

                day_buckets[day]["pnl_sum"] += pnl_pct
                day_buckets[day]["count"] += 1

                timeframe_buckets[timeframe]["pnl_sum"] += pnl_pct
                timeframe_buckets[timeframe]["count"] += 1

                asset_buckets[symbol]["pnl_sum"] += pnl_pct
                asset_buckets[symbol]["count"] += 1

                total_trades += 1

        def _format_bucket(name: str | int, value: dict[str, float]) -> dict[str, Any]:
            count = int(value["count"])
            avg = (value["pnl_sum"] / count) if count > 0 else 0.0
            return {
                "key": name,
                "count": count,
                "avg_pnl_pct": round(avg, 4),
            }

        return {
            "status": "ok",
            "total_trades": total_trades,
            "hour_of_day": [_format_bucket(h, hour_buckets[h]) for h in range(24)],
            "day_of_week": [_format_bucket(d, day_buckets[d]) for d in range(7)],
            "timeframe": [_format_bucket(tf, val) for tf, val in sorted(timeframe_buckets.items())],
            "asset": [_format_bucket(sym, val) for sym, val in sorted(asset_buckets.items())],
        }

    async def get_performance_heatmaps(
        self,
        user_id: str,
        symbol: str | None = None,
        timeframe: str | None = None,
        limit: int = 300,
    ) -> dict[str, Any]:
        rows = await self._load_completed_backtests(
            user_id=user_id,
            symbol=symbol,
            timeframe=timeframe,
            limit=limit,
        )
        return self._build_heatmap_payload(rows)

    async def build_weekly_report(
        self,
        user_id: str,
        end_at: datetime | None = None,
        lookback_days: int = 7,
    ) -> dict[str, Any]:
        end_utc = end_at or datetime.now(timezone.utc)
        if end_utc.tzinfo is None:
            end_utc = end_utc.replace(tzinfo=timezone.utc)
        start_utc = end_utc - timedelta(days=max(1, int(lookback_days)))

        rows = await self._load_completed_backtests(
            user_id=user_id,
            limit=1000,
            start=start_utc,
            end=end_utc,
        )

        total_backtests = len(rows)
        total_trades = sum(int((row.get("results") or {}).get("total_trades", 0) or 0) for row in rows)
        avg_return = self._aggregate_numeric(rows, "total_return_pct")
        avg_sharpe = self._aggregate_numeric(rows, "sharpe_ratio")
        avg_win_rate = self._aggregate_numeric(rows, "win_rate")
        avg_profit_factor = self._aggregate_numeric(rows, "profit_factor")

        best = None
        worst = None
        if rows:
            sorted_rows = sorted(rows, key=lambda row: float((row.get("results") or {}).get("total_return_pct", 0.0) or 0.0))
            worst = sorted_rows[0]
            best = sorted_rows[-1]

        regime_payload = await self.get_regime_comparison(user_id=user_id, limit=1000)
        heatmap_payload = self._build_heatmap_payload(rows)

        report = {
            "report_id": f"wr_{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}",
            "user_id": user_id,
            "period": {
                "start": start_utc,
                "end": end_utc,
                "lookback_days": int(lookback_days),
            },
            "summary": {
                "total_backtests": total_backtests,
                "total_trades": total_trades,
                "avg_total_return_pct": avg_return,
                "avg_sharpe_ratio": avg_sharpe,
                "avg_win_rate": avg_win_rate,
                "avg_profit_factor": avg_profit_factor,
            },
            "best_backtest": {
                "backtest_id": (best or {}).get("backtest_id"),
                "symbol": (best or {}).get("symbol"),
                "timeframe": (best or {}).get("timeframe"),
                "total_return_pct": float(((best or {}).get("results") or {}).get("total_return_pct", 0.0) or 0.0),
            } if best else None,
            "worst_backtest": {
                "backtest_id": (worst or {}).get("backtest_id"),
                "symbol": (worst or {}).get("symbol"),
                "timeframe": (worst or {}).get("timeframe"),
                "total_return_pct": float(((worst or {}).get("results") or {}).get("total_return_pct", 0.0) or 0.0),
            } if worst else None,
            "regime_comparison": regime_payload.get("items", []),
            "heatmaps": {
                "hour_of_day": heatmap_payload.get("hour_of_day", []),
                "day_of_week": heatmap_payload.get("day_of_week", []),
                "timeframe": heatmap_payload.get("timeframe", []),
                "asset": heatmap_payload.get("asset", []),
            },
            "generated_at": datetime.now(timezone.utc),
        }
        return report

    async def generate_and_store_weekly_report(
        self,
        user_id: str,
        end_at: datetime | None = None,
        lookback_days: int = 7,
        trigger: str = "manual",
    ) -> dict[str, Any]:
        report = await self.build_weekly_report(
            user_id=user_id,
            end_at=end_at,
            lookback_days=lookback_days,
        )
        report["trigger"] = trigger
        await self.weekly_reports.insert_one(report)
        return report

    async def list_weekly_reports(self, user_id: str, limit: int = 20) -> dict[str, Any]:
        cursor = self.weekly_reports.find({"user_id": user_id}).sort("generated_at", -1).limit(limit)
        rows = await cursor.to_list(length=limit)
        return {
            "status": "ok",
            "count": len(rows),
            "items": rows,
        }
