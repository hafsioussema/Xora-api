"""
Data Collector Router
Endpoints for triggering data collection and querying raw data.
"""
import structlog
from fastapi import APIRouter, Depends, Query, HTTPException

from app.dependencies import get_authenticated_user_id, get_database, get_redis
from redis.asyncio import Redis
import orjson
from app.services.data_collector import DataCollectorService
from app.services.data_sources.market_client import MarketClient
from app.services.pattern_detection import PatternDetectionService
from app.config import settings

logger = structlog.get_logger(__name__)
router = APIRouter(
    prefix="/api/v1/data",
    tags=["Data Collector"],
    dependencies=[Depends(get_authenticated_user_id)],
)


def _service(db=Depends(get_database)) -> DataCollectorService:
    if db is None:
        raise HTTPException(status_code=503, detail="MongoDB is not connected")
    return DataCollectorService(db)


def _pattern_service() -> PatternDetectionService:
    return PatternDetectionService()


# ── Collection triggers ─────────────────────────────────────

@router.post("/collect")
async def collect_all_data(
    symbol: str = Query(default="HBAR/USDT"),
    svc: DataCollectorService = Depends(_service),
):
    """Trigger full data collection from all sources for a symbol."""
    return await svc.collect_all(symbol)


@router.post("/collect/market")
async def collect_market(
    symbol: str = Query(default="HBAR/USDT"),
    timeframe: str = Query(default="1h"),
    limit: int = Query(default=100, le=500),
    svc: DataCollectorService = Depends(_service),
):
    """Collect OHLCV market data from Binance."""
    try:
        logger.info(f"Collecting market data for {symbol} {timeframe}...")
        result = await svc.collect_market_data(symbol, timeframe, limit)
        logger.info(f"✓ Collected {result.get('candles_upserted', 0)} candles for {symbol}")
        return result
    except Exception as exc:
        logger.error(f"Market collection failed: {exc}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to collect market data: {str(exc)}")


@router.post("/collect/onchain")
async def collect_onchain(
    symbol: str = Query(default="HBAR"),
    svc: DataCollectorService = Depends(_service),
):
    """Collect on-chain metrics from Hedera Mirror Node."""
    return await svc.collect_onchain_metrics(symbol)


@router.post("/collect/fear-greed")
async def collect_fear_greed(
    svc: DataCollectorService = Depends(_service),
):
    """Collect current Fear & Greed Index."""
    return await svc.collect_fear_greed()


@router.post("/collect/news")
async def collect_news(
    symbol: str = Query(default="HBAR"),
    svc: DataCollectorService = Depends(_service),
):
    """Collect news sentiment from CryptoPanic."""
    return await svc.collect_news_sentiment(symbol)


@router.post("/refresh")
async def refresh_market_data(
    symbol: str = Query(default="HBAR/USDT"),
    timeframe: str = Query(default="1h"),
    limit: int = Query(default=100, le=500),
    svc: DataCollectorService = Depends(_service),
):
    """Refresh market data by collecting fresh candles from Binance."""
    try:
        logger.info(f"Refreshing market data for {symbol} {timeframe}...")
        result = await svc.collect_market_data(symbol, timeframe, limit)
        logger.info(f"✓ Refreshed {result.get('candles_upserted', 0)} candles for {symbol}")
        return result
    except Exception as exc:
        logger.error(f"Market refresh failed: {exc}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to refresh market data: {str(exc)}")


# ── Query endpoints ──────────────────────────────────────────

@router.get("/market/{symbol:path}")
async def get_market_data(
    symbol: str,
    timeframe: str = Query(default="1h"),
    limit: int = Query(default=100, le=1000),
    db=Depends(get_database),
    redis_client: Redis | None = Depends(get_redis),
):
    """Query stored market OHLCV data with 30s caching."""
    cache_key = None
    if redis_client:
        cache_key = f"market_data:{symbol}:{timeframe}:{limit}"
        try:
            cached = await redis_client.get(cache_key)
            if cached:
                return orjson.loads(cached)
        except Exception as exc:
            logger.warning(f"Redis get failed for {cache_key}: {exc}")

    result = None
    if db is not None:
        svc = DataCollectorService(db)
        result = await svc.get_market_data(symbol, timeframe, limit)
    else:
        # Degraded mode fallback: fetch candles directly from exchange.
        market_client = MarketClient(
            api_key=settings.binance_api_key,
            api_secret=settings.binance_api_secret,
        )
        try:
            result = await market_client.fetch_ohlcv(symbol=symbol, timeframe=timeframe, limit=limit)
        finally:
            await market_client.close()

    if redis_client and result is not None and cache_key:
        try:
            await redis_client.setex(cache_key, 30, orjson.dumps(result))
        except Exception as exc:
            logger.warning(f"Redis set failed for {cache_key}: {exc}")

    return result


@router.get("/patterns/{symbol:path}")
async def get_pattern_detection(
    symbol: str,
    timeframe: str = Query(default="1h"),
    limit: int = Query(default=220, ge=50, le=1000),
    lookback: int = Query(default=180, ge=30, le=600),
    db=Depends(get_database),
    pattern_svc: PatternDetectionService = Depends(_pattern_service),
):
    """Detect chart patterns from stored OHLCV candles for frontend chart overlays."""
    if db is not None:
        svc = DataCollectorService(db)
        candles = await svc.get_market_data(symbol, timeframe, limit)
    else:
        market_client = MarketClient(
            api_key=settings.binance_api_key,
            api_secret=settings.binance_api_secret,
        )
        try:
            candles = await market_client.fetch_ohlcv(symbol=symbol, timeframe=timeframe, limit=limit)
        finally:
            await market_client.close()

    if not candles:
        return {
            "status": "ok",
            "symbol": symbol,
            "timeframe": timeframe,
            "candles_analyzed": 0,
            "patterns": [],
            "message": "No candle data available for this symbol/timeframe",
        }

    detection = pattern_svc.detect_patterns(candles=candles, lookback=lookback)
    detection["symbol"] = symbol
    detection["timeframe"] = timeframe
    return detection


@router.get("/onchain/{symbol:path}")
async def get_onchain_data(
    symbol: str,
    limit: int = Query(default=100, le=1000),
    svc: DataCollectorService = Depends(_service),
):
    """Query stored on-chain metrics."""
    return await svc.get_onchain_data(symbol, limit)


@router.get("/sentiment/{symbol:path}")
async def get_sentiment_data(
    symbol: str,
    limit: int = Query(default=100, le=1000),
    svc: DataCollectorService = Depends(_service),
):
    """Query stored sentiment data."""
    return await svc.get_sentiment_data(symbol, limit)
