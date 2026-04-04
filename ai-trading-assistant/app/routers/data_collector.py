"""
Data Collector Router
Endpoints for triggering data collection and querying raw data.
"""
import logging
from fastapi import APIRouter, Depends, Query, HTTPException
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.dependencies import get_authenticated_user_id, get_database
from app.services.data_collector import DataCollectorService

logger = logging.getLogger(__name__)
router = APIRouter(
    prefix="/api/v1/data",
    tags=["Data Collector"],
)


def _service(db: AsyncIOMotorDatabase = Depends(get_database)) -> DataCollectorService:
    if db is None:
        raise HTTPException(status_code=503, detail="MongoDB is not connected")
    return DataCollectorService(db)


# ── Collection triggers ─────────────────────────────────────

@router.post("/collect", dependencies=[Depends(get_authenticated_user_id)])
async def collect_all_data(
    symbol: str = Query(default="HBAR/USDT"),
    svc: DataCollectorService = Depends(_service),
):
    """Trigger full data collection from all sources for a symbol."""
    return await svc.collect_all(symbol)


@router.post("/collect/market", dependencies=[Depends(get_authenticated_user_id)])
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


@router.post("/collect/onchain", dependencies=[Depends(get_authenticated_user_id)])
async def collect_onchain(
    symbol: str = Query(default="HBAR"),
    svc: DataCollectorService = Depends(_service),
):
    """Collect on-chain metrics from Hedera Mirror Node."""
    return await svc.collect_onchain_metrics(symbol)


@router.post("/collect/fear-greed", dependencies=[Depends(get_authenticated_user_id)])
async def collect_fear_greed(
    svc: DataCollectorService = Depends(_service),
):
    """Collect current Fear & Greed Index."""
    return await svc.collect_fear_greed()


@router.post("/collect/news", dependencies=[Depends(get_authenticated_user_id)])
async def collect_news(
    symbol: str = Query(default="HBAR"),
    svc: DataCollectorService = Depends(_service),
):
    """Collect news sentiment from CryptoPanic."""
    return await svc.collect_news_sentiment(symbol)


@router.post("/collect/btc-dominance", dependencies=[Depends(get_authenticated_user_id)])
async def collect_btc_dominance(
    svc: DataCollectorService = Depends(_service),
):
    """Collect BTC dominance from CoinGecko."""
    return await svc.collect_btc_dominance()


@router.post("/collect/macro", dependencies=[Depends(get_authenticated_user_id)])
async def collect_macro_signals(
    svc: DataCollectorService = Depends(_service),
):
    """Collect macro proxy signals from public FRED endpoints."""
    return await svc.collect_macro_signals()


@router.post("/refresh", dependencies=[Depends(get_authenticated_user_id)])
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
    svc: DataCollectorService = Depends(_service),
):
    """Query stored market OHLCV data."""
    return await svc.get_market_data(symbol, timeframe, limit)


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


@router.get("/external/{symbol:path}")
async def get_external_signals(
    symbol: str,
    signal_type: str | None = Query(default=None),
    limit: int = Query(default=100, le=1000),
    svc: DataCollectorService = Depends(_service),
):
    """Query stored external signals."""
    return await svc.get_external_signals(symbol, signal_type=signal_type, limit=limit)
