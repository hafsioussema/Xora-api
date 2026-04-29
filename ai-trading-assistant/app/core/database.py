"""
MongoDB connection manager using Motor (async driver).
Handles client lifecycle, database access, collection creation,
and index bootstrapping on application startup.
"""
import structlog
from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase
from pymongo import ASCENDING, DESCENDING
from app.config import settings

logger = structlog.get_logger(__name__)

# ── Module-level client reference ────────────────────────────
_client: AsyncIOMotorClient | None = None
_db: AsyncIOMotorDatabase | None = None
_connected: bool = False


# ── Time-series collection definitions ───────────────────────
TIME_SERIES_COLLECTIONS = {
    "market_data": {
        "timeField": "timestamp",
        "metaField": "symbol",
        "granularity": "hours",
    },
    "onchain_metrics": {
        "timeField": "timestamp",
        "metaField": "symbol",
        "granularity": "hours",
    },
    "sentiment_data": {
        "timeField": "timestamp",
        "metaField": "symbol",
        "granularity": "minutes",
    },
}


# ── Index definitions per collection ─────────────────────────
COLLECTION_INDEXES = {
    "market_data": [
        {
            "keys": [("symbol", ASCENDING), ("timeframe", ASCENDING), ("timestamp", DESCENDING)],
            "name": "idx_symbol_timeframe_ts",
        },
        {
            "keys": [("timestamp", DESCENDING)],
            "name": "idx_timestamp_desc",
        },
    ],
    "onchain_metrics": [
        {
            "keys": [("symbol", ASCENDING), ("metric_type", ASCENDING), ("timestamp", DESCENDING)],
            "name": "idx_symbol_metric_ts",
        },
        {
            "keys": [("timestamp", DESCENDING)],
            "name": "idx_timestamp_desc",
        },
    ],
    "sentiment_data": [
        {
            "keys": [("symbol", ASCENDING), ("source", ASCENDING), ("timestamp", DESCENDING)],
            "name": "idx_symbol_source_ts",
        },
        {
            "keys": [("timestamp", DESCENDING)],
            "name": "idx_timestamp_desc",
        },
    ],
    "features": [
        {
            "keys": [("symbol", ASCENDING), ("timeframe", ASCENDING), ("timestamp", DESCENDING)],
            "unique": True,
            "name": "idx_symbol_timeframe_ts",
        },
        {
            "keys": [("feature_set_version", ASCENDING), ("timestamp", DESCENDING)],
            "name": "idx_version_ts",
        },
    ],
    "predictions": [
        {
            "keys": [("symbol", ASCENDING), ("timeframe", ASCENDING), ("timestamp", DESCENDING)],
            "name": "idx_symbol_timeframe_ts",
        },
        {
            "keys": [("model_type", ASCENDING), ("timestamp", DESCENDING)],
            "name": "idx_model_type_ts",
        },
        {
            "keys": [("timestamp", ASCENDING)],
            "name": "idx_ttl_timestamp_30d",
            "expireAfterSeconds": 2592000,
        },
    ],
    "model_versions": [
        {
            "keys": [("version_id", ASCENDING)],
            "unique": True,
            "name": "idx_version_id",
        },
        {
            "keys": [("model_type", ASCENDING), ("symbol", ASCENDING), ("is_active", ASCENDING)],
            "name": "idx_type_symbol_active",
        },
        {
            "keys": [("created_at", ASCENDING)],
            "name": "idx_ttl_model_artifacts",
            "expireAfterSeconds": int(settings.retention_model_artifacts_days) * 86400,
        },
    ],
    "backtests": [
        {
            "keys": [("backtest_id", ASCENDING)],
            "unique": True,
            "name": "idx_backtest_id",
        },
        {
            "keys": [("strategy_name", ASCENDING), ("symbol", ASCENDING)],
            "name": "idx_strategy_symbol",
        },
        {
            "keys": [("status", ASCENDING), ("created_at", DESCENDING)],
            "name": "idx_status_created",
        },
    ],
    "alerts": [
        {
            "keys": [("alert_id", ASCENDING)],
            "unique": True,
            "name": "idx_alert_id",
        },
        {
            "keys": [("acknowledged", ASCENDING), ("severity", ASCENDING), ("created_at", DESCENDING)],
            "name": "idx_active_alerts",
        },
        {
            "keys": [("symbol", ASCENDING), ("type", ASCENDING), ("created_at", DESCENDING)],
            "name": "idx_symbol_type_created",
        },
        {
            "keys": [("timestamp", ASCENDING)],
            "name": "idx_ttl_timestamp_30d",
            "expireAfterSeconds": 2592000,
        },
    ],
    "risk_signals": [
        {
            "keys": [("symbol", ASCENDING), ("timeframe", ASCENDING), ("timestamp", DESCENDING)],
            "name": "idx_symbol_timeframe_ts",
        },
        {
            "keys": [("risk_level", ASCENDING), ("timestamp", DESCENDING)],
            "name": "idx_risk_level_ts",
        },
        {
            "keys": [("timestamp", ASCENDING)],
            "name": "idx_ttl_timestamp_30d",
            "expireAfterSeconds": 2592000,
        },
    ],
    "explanations": [
        {
            "keys": [("prediction_id", ASCENDING)],
            "unique": True,
            "name": "idx_prediction_id",
        },
        {
            "keys": [("symbol", ASCENDING), ("timeframe", ASCENDING), ("timestamp", DESCENDING)],
            "name": "idx_symbol_timeframe_ts",
        },
        {
            "keys": [("timestamp", ASCENDING)],
            "name": "idx_ttl_timestamp_30d",
            "expireAfterSeconds": 2592000,
        },
    ],
    "llm_usage_ledger": [
        {
            "keys": [("timestamp", DESCENDING)],
            "name": "idx_timestamp_desc",
        },
        {
            "keys": [("user_id", ASCENDING), ("date_key", ASCENDING)],
            "name": "idx_user_date",
        },
        {
            "keys": [("tenant_id", ASCENDING), ("date_key", ASCENDING)],
            "name": "idx_tenant_date",
        },
        {
            "keys": [("workspace_id", ASCENDING), ("date_key", ASCENDING)],
            "name": "idx_workspace_date",
        },
    ],
    "llm_usage_daily_agg": [
        {
            "keys": [("scope_type", ASCENDING), ("scope_id", ASCENDING), ("date_key", ASCENDING)],
            "name": "idx_scope_date_unique",
            "unique": True,
        },
        {
            "keys": [("date_key", DESCENDING)],
            "name": "idx_date_desc",
        },
    ],
    "llm_quota_alerts": [
        {
            "keys": [("timestamp", DESCENDING)],
            "name": "idx_timestamp_desc",
        },
        {
            "keys": [("scope_type", ASCENDING), ("scope_id", ASCENDING), ("date_key", ASCENDING)],
            "name": "idx_scope_date",
        },
    ],
    "trading_product_events": [
        {"keys": [("timestamp", DESCENDING)], "name": "idx_timestamp_desc"},
        {"keys": [("user_id", ASCENDING), ("event_name", ASCENDING), ("timestamp", DESCENDING)], "name": "idx_user_event_ts"},
        {"keys": [("session_id", ASCENDING), ("timestamp", DESCENDING)], "name": "idx_session_ts"},
    ],
    "request_traces": [
        {"keys": [("timestamp", DESCENDING)], "name": "idx_timestamp_desc"},
        {"keys": [("correlation_id", ASCENDING)], "name": "idx_correlation_id"},
        {"keys": [("route", ASCENDING), ("timestamp", DESCENDING)], "name": "idx_route_ts"},
    ],
    "slo_alerts": [
        {"keys": [("timestamp", DESCENDING)], "name": "idx_timestamp_desc"},
        {"keys": [("alert_type", ASCENDING), ("timestamp", DESCENDING)], "name": "idx_alert_type_ts"},
    ],
    "drift_calibration_alerts": [
        {"keys": [("timestamp", DESCENDING)], "name": "idx_timestamp_desc"},
        {"keys": [("user_id", ASCENDING), ("symbol", ASCENDING), ("timeframe", ASCENDING), ("timestamp", DESCENDING)], "name": "idx_user_symbol_tf_ts"},
    ],
    "ml_training_runs": [
        {"keys": [("timestamp", DESCENDING)], "name": "idx_timestamp_desc"},
        {"keys": [("symbol", ASCENDING), ("timeframe", ASCENDING), ("timestamp", DESCENDING)], "name": "idx_symbol_tf_ts"},
        {"keys": [("run_id", ASCENDING)], "name": "idx_run_id", "unique": True},
        {"keys": [("timestamp", ASCENDING)], "name": "idx_ttl_ml_training_runs", "expireAfterSeconds": int(settings.retention_model_artifacts_days) * 86400},
    ],
    "ml_dataset_snapshots": [
        {"keys": [("run_id", ASCENDING)], "name": "idx_run_id"},
        {"keys": [("timestamp", DESCENDING)], "name": "idx_timestamp_desc"},
        {"keys": [("timestamp", ASCENDING)], "name": "idx_ttl_ml_dataset_snapshots", "expireAfterSeconds": int(settings.retention_model_artifacts_days) * 86400},
    ],
    "ml_quality_alerts": [
        {"keys": [("timestamp", DESCENDING)], "name": "idx_timestamp_desc"},
        {"keys": [("alert_type", ASCENDING), ("symbol", ASCENDING), ("timeframe", ASCENDING), ("timestamp", DESCENDING)], "name": "idx_alert_type_symbol_tf_ts"},
    ],
    "chat_history": [
        {"keys": [("user_id", ASCENDING), ("session_id", ASCENDING), ("timestamp", DESCENDING)], "name": "idx_user_session_ts"},
        {"keys": [("timestamp", ASCENDING)], "name": "idx_ttl_chat_history", "expireAfterSeconds": int(settings.retention_chat_history_days) * 86400},
    ],
    "decision_history": [
        {"keys": [("user_id", ASCENDING), ("created_at", DESCENDING)], "name": "idx_user_created"},
        {"keys": [("recommendation.signal_id", ASCENDING)], "name": "idx_signal_id"},
        {"keys": [("created_at", ASCENDING)], "name": "idx_ttl_decision_history", "expireAfterSeconds": int(settings.retention_decision_history_days) * 86400},
    ],
    "decision_audit_trail": [
        {"keys": [("signal_id", ASCENDING)], "name": "idx_signal_id"},
        {"keys": [("timestamp", DESCENDING)], "name": "idx_timestamp_desc"},
        {"keys": [("chain_hash", ASCENDING)], "name": "idx_chain_hash"},
    ],
}


async def connect_to_mongo() -> None:
    """
    Create Motor client and bootstrap collections / indexes.
    Gracefully handles connection failures — the app starts in
    degraded mode if MongoDB is unreachable.
    """
    global _client, _db, _connected

    try:
        _client = AsyncIOMotorClient(
            settings.mongo_uri,
            maxPoolSize=settings.mongo_max_pool_size,
            minPoolSize=settings.mongo_min_pool_size,
            maxIdleTimeMS=settings.mongo_max_idle_time_ms,
            serverSelectionTimeoutMS=30000,
            connectTimeoutMS=30000,
        )
        _db = _client[settings.mongo_db_name]

        # Verify connectivity with a ping
        await _client.admin.command("ping")
        logger.info(" MongoDB connected at %s", settings.mongo_uri)

        # ── Create time-series collections if missing ────────
        existing = await _db.list_collection_names()
        for col_name, ts_opts in TIME_SERIES_COLLECTIONS.items():
            if col_name not in existing:
                await _db.create_collection(col_name, timeseries=ts_opts)
                logger.info("  Created time-series collection: %s", col_name)

        # TTL for time-series sentiment_data (90 days).
        # Time-series collections should use collection-level expiry.
        try:
            await _db.command({
                "collMod": "sentiment_data",
                "expireAfterSeconds": 7776000,
            })
            logger.info("  Applied sentiment_data TTL (90 days) via collMod.")
        except Exception as exc:
            logger.warning("   Could not apply sentiment_data TTL via collMod: %s", exc)

        # ── Ensure indexes ───────────────────────────────────
        for col_name, indexes in COLLECTION_INDEXES.items():
            collection = _db[col_name]
            for idx in indexes:
                create_kwargs = {
                    "unique": idx.get("unique", False),
                    "name": idx["name"],
                    "background": True,
                }
                if "expireAfterSeconds" in idx:
                    create_kwargs["expireAfterSeconds"] = idx["expireAfterSeconds"]
                try:
                    await collection.create_index(idx["keys"], **create_kwargs)
                except Exception as exc:
                    logger.warning(
                        "   Failed to ensure index %s on %s: %s",
                        idx["name"],
                        col_name,
                        exc,
                    )
        logger.info("  All indexes ensured.")
        _connected = True

    except Exception as exc:
        logger.warning(
            "  MongoDB unavailable (%s) — running in degraded mode. "
            "Data endpoints will return errors until MongoDB is reachable.",
            exc,
        )
        _client = None
        _db = None
        _connected = False


async def close_mongo_connection() -> None:
    """Close the Motor client."""
    global _client, _db, _connected
    if _client is not None:
        _client.close()
        _client = None
        _db = None
        _connected = False


def get_database() -> AsyncIOMotorDatabase | None:
    """Return the database instance, or None if not connected."""
    return _db


def is_connected() -> bool:
    """Check if MongoDB is connected."""
    return _connected
