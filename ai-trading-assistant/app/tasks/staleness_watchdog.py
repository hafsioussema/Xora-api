"""
Staleness Watchdog — Independent self-healing background loop.

Runs on a plain ``asyncio.sleep`` loop (independent of APScheduler) and
periodically checks data freshness.  If market data or predictions are
stale beyond configured thresholds, it triggers an emergency data
collection and/or full pipeline re-run.

It also monitors the scheduler heartbeat: if no heartbeat is found
within ``scheduler_heartbeat_max_age_seconds``, it logs a CRITICAL alert
so operators know the scheduler has died.

This module is started from ``main.py`` as a fire-and-forget task.
"""

import asyncio
from datetime import datetime, timezone, timedelta

import structlog

from app.config import settings
from app.core.database import get_database

logger = structlog.get_logger(__name__)

_watchdog_task: asyncio.Task | None = None


async def _check_and_heal() -> None:
    """Single watchdog iteration."""
    db = get_database()
    if db is None:
        logger.warning("staleness_watchdog_skip_no_db")
        return

    now = datetime.now(timezone.utc)

    # ── 1. Check scheduler heartbeat ────────────────────────────────
    heartbeat = await db["scheduler_heartbeats"].find_one(
        {}, sort=[("timestamp", -1)], projection={"timestamp": 1, "_id": 0}
    )
    if heartbeat and "timestamp" in heartbeat:
        hb_ts: datetime = heartbeat["timestamp"]
        if hasattr(hb_ts, "tzinfo") and hb_ts.tzinfo is None:
            hb_ts = hb_ts.replace(tzinfo=timezone.utc)
        hb_age = (now - hb_ts).total_seconds()
        if hb_age > settings.scheduler_heartbeat_max_age_seconds:
            logger.critical(
                "staleness_watchdog_scheduler_dead",
                heartbeat_age_seconds=round(hb_age, 1),
                threshold=settings.scheduler_heartbeat_max_age_seconds,
            )
            await db["watchdog_events"].insert_one({
                "timestamp": now,
                "event": "scheduler_dead",
                "heartbeat_age_seconds": round(hb_age, 1),
            })
    else:
        # No heartbeat at all — scheduler may not have started yet; tolerate for 5 min after boot.
        logger.warning("staleness_watchdog_no_heartbeat_found")

    # ── 2. Check per-symbol freshness ──────────────────────────────
    symbols = [s.strip() for s in settings.trading_supported_symbols.split(",") if s.strip()]
    if not symbols:
        symbols = ["HBAR/USDT"]

    semaphore = asyncio.Semaphore(3)

    async def _check_symbol(symbol: str):
        # ── 2a. Check market data freshness
        market_latest = await db["market_data"].find_one(
            {"symbol": symbol}, sort=[("timestamp", -1)], projection={"timestamp": 1, "_id": 0}
        )
        market_stale = True
        market_age: float = 99999.0
        if market_latest and "timestamp" in market_latest:
            ts = market_latest["timestamp"]
            if hasattr(ts, "tzinfo") and ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            market_age = (now - ts).total_seconds()
            market_stale = market_age > settings.staleness_market_max_age_seconds

        # ── 2b. Check prediction freshness
        pred_latest = await db["predictions"].find_one(
            {"symbol": symbol}, sort=[("timestamp", -1)], projection={"timestamp": 1, "_id": 0}
        )
        pred_stale = True
        pred_age: float = 99999.0
        if pred_latest and "timestamp" in pred_latest:
            ts = pred_latest["timestamp"]
            if hasattr(ts, "tzinfo") and ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            pred_age = (now - ts).total_seconds()
            pred_stale = pred_age > settings.staleness_prediction_max_age_seconds

        if not market_stale and not pred_stale:
            logger.debug(
                "staleness_watchdog_ok",
                symbol=symbol,
                market_age_s=round(market_age, 0),
                prediction_age_s=round(pred_age, 0),
            )
            return

        # ── Trigger emergency collection / pipeline
        logger.warning(
            "staleness_watchdog_triggered",
            symbol=symbol,
            market_stale=market_stale,
            market_age_s=round(market_age, 0),
            pred_stale=pred_stale,
            pred_age_s=round(pred_age, 0),
        )

        await db["watchdog_events"].insert_one({
            "timestamp": now,
            "event": "staleness_detected",
            "symbol": symbol,
            "market_stale": market_stale,
            "market_age_seconds": round(market_age, 0),
            "prediction_stale": pred_stale,
            "prediction_age_seconds": round(pred_age, 0),
        })

        if market_stale:
            try:
                from app.services.data_collector import DataCollectorService
                collector = DataCollectorService(db)
                async with semaphore:
                    result = await collector.collect_market_data(symbol, "1h", 100)
                logger.info("staleness_watchdog_market_collected", symbol=symbol, result=result)
            except Exception as exc:
                logger.error("staleness_watchdog_market_collection_failed", symbol=symbol, error=str(exc))

        if pred_stale:
            try:
                # Import lazily to avoid circular imports
                from app.tasks.scheduler import _collect_compute_predict_explain_risk_alert
                await _collect_compute_predict_explain_risk_alert()
                logger.info("staleness_watchdog_full_pipeline_triggered", symbol=symbol)
            except Exception as exc:
                logger.error("staleness_watchdog_pipeline_failed", symbol=symbol, error=str(exc))

    tasks = [_check_symbol(sym) for sym in symbols]
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)


async def _watchdog_loop() -> None:
    """Infinite loop that checks freshness on a fixed interval."""
    interval = max(30, settings.staleness_watchdog_check_interval_seconds)
    logger.info(
        "staleness_watchdog_started",
        check_interval_seconds=interval,
        market_threshold=settings.staleness_market_max_age_seconds,
        prediction_threshold=settings.staleness_prediction_max_age_seconds,
    )

    # Initial grace period — give the scheduler time to run once on startup
    await asyncio.sleep(min(interval, 60))

    while True:
        try:
            await _check_and_heal()
        except Exception as exc:
            logger.error("staleness_watchdog_iteration_error", error=str(exc), exc_info=True)
        await asyncio.sleep(interval)


def start_staleness_watchdog() -> asyncio.Task | None:
    """Start the watchdog as a fire-and-forget background task.  Returns the Task handle."""
    global _watchdog_task

    if not settings.staleness_watchdog_enabled:
        logger.info("staleness_watchdog_disabled")
        return None

    if _watchdog_task is not None and not _watchdog_task.done():
        logger.info("staleness_watchdog_already_running")
        return _watchdog_task

    _watchdog_task = asyncio.create_task(_watchdog_loop())
    _watchdog_task.add_done_callback(
        lambda t: logger.critical("staleness_watchdog_crashed", error=str(t.exception()))
        if not t.cancelled() and t.exception() else None
    )
    return _watchdog_task


def stop_staleness_watchdog() -> None:
    """Cancel the watchdog task."""
    global _watchdog_task
    if _watchdog_task and not _watchdog_task.done():
        _watchdog_task.cancel()
        logger.info("staleness_watchdog_stopped")
    _watchdog_task = None
