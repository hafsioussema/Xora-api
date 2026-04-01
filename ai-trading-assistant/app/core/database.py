"""
MongoDB connection manager using Motor (async driver).
Handles client lifecycle, database access, collection creation,
and index bootstrapping on application startup.
"""
import logging
from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase
from pymongo import ASCENDING, DESCENDING
from app.config import settings

logger = logging.getLogger(__name__)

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
    "chat_sessions": [
        {
            "keys": [("user_id", ASCENDING), ("session_id", ASCENDING)],
            "unique": True,
            "name": "user_session_compound",
        },
    ],
    "chat_history": [
        {
            "keys": [("user_id", ASCENDING), ("session_id", ASCENDING), ("timestamp", DESCENDING)],
            "name": "chat_history_user_session_ts",
        },
        {
            "keys": [("user_id", ASCENDING), ("timestamp", DESCENDING)],
            "name": "chat_history_user_ts",
        },
        {
            "keys": [("user_id", ASCENDING), ("session_id", ASCENDING), ("id", ASCENDING)],
            "unique": True,
            "name": "chat_history_user_session_message_id",
        },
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
            serverSelectionTimeoutMS=30000,
            connectTimeoutMS=30000,
            maxPoolSize=max(1, int(settings.mongo_max_pool_size)),
            minPoolSize=max(0, int(settings.mongo_min_pool_size)),
            maxIdleTimeMS=max(1000, int(settings.mongo_max_idle_time_ms)),
        )
        _db = _client[settings.mongo_db_name]

        # Verify connectivity with a ping
        await _client.admin.command("ping")
        logger.info("✅ MongoDB connected at %s", settings.mongo_uri)
        logger.info(
            "mongo_pool_config",
            extra={
                "maxPoolSize": max(1, int(settings.mongo_max_pool_size)),
                "minPoolSize": max(0, int(settings.mongo_min_pool_size)),
                "maxIdleTimeMS": max(1000, int(settings.mongo_max_idle_time_ms)),
            },
        )

        # ── Create time-series collections if missing ────────
        existing = await _db.list_collection_names()
        for col_name, ts_opts in TIME_SERIES_COLLECTIONS.items():
            if col_name not in existing:
                await _db.create_collection(col_name, timeseries=ts_opts)
                logger.info("  📦 Created time-series collection: %s", col_name)

        # TTL for time-series sentiment_data (90 days).
        # Time-series collections should use collection-level expiry.
        try:
            await _db.command({
                "collMod": "sentiment_data",
                "expireAfterSeconds": 7776000,
            })
            logger.info("  🧹 Applied sentiment_data TTL (90 days) via collMod.")
        except Exception as exc:
            logger.warning("  ⚠️ Could not apply sentiment_data TTL via collMod: %s", exc)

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
                        "  ⚠️ Failed to ensure index %s on %s: %s",
                        idx["name"],
                        col_name,
                        exc,
                    )
        logger.info("  📇 All indexes ensured.")
        _connected = True

    except Exception as exc:
        logger.warning(
            "⚠️  MongoDB unavailable (%s) — running in degraded mode. "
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
