"""
Data Collector Service
Fetches market (OHLCV), on-chain (Hedera Mirror Node), and sentiment data
from real external sources and persists them via repositories.
"""
import logging
from datetime import datetime, timezone
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.config import settings
from app.repositories.market_data_repo import MarketDataRepository
from app.repositories.onchain_metrics_repo import OnchainMetricsRepository
from app.repositories.sentiment_data_repo import SentimentDataRepository
from app.repositories.external_signals_repo import ExternalSignalsRepository
from app.services.data_sources.market_client import MarketClient
from app.services.data_sources.hedera_client import HederaClient
from app.services.data_sources.fear_greed_client import FearGreedClient
from app.services.data_sources.news_client import NewsClient
from app.services.data_sources.btc_dominance_client import BtcDominanceClient
from app.services.data_sources.macro_client import MacroClient

logger = logging.getLogger(__name__)


class DataCollectorService:
    """Orchestrates data ingestion from multiple real sources."""

    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.market_repo = MarketDataRepository(db)
        self.onchain_repo = OnchainMetricsRepository(db)
        self.sentiment_repo = SentimentDataRepository(db)
        self.external_repo = ExternalSignalsRepository(db)

    # ── Market Data (ccxt / Binance) ─────────────────────────
    async def collect_market_data(
        self, symbol: str = "HBAR/USDT", timeframe: str = "1h", limit: int = 100
    ) -> dict:
        """Fetch OHLCV candles from Binance via ccxt and upsert into MongoDB."""
        market_client = MarketClient(
            api_key=settings.binance_api_key,
            api_secret=settings.binance_api_secret,
        )
        try:
            candles = await market_client.fetch_ohlcv(symbol, timeframe, limit)

            inserted = 0
            for candle in candles:
                await self.market_repo.upsert_candle(candle)
                inserted += 1
        finally:
            await market_client.close()

        return {
            "status": "collected",
            "source": "binance",
            "symbol": symbol,
            "timeframe": timeframe,
            "candles_upserted": inserted,
        }

    # ── On-Chain Metrics (Hedera Mirror Node) ────────────────
    async def collect_onchain_metrics(self, symbol: str = "HBAR") -> dict:
        """Fetch on-chain metrics from Hedera Mirror Node and upsert."""
        hedera_client = HederaClient()
        try:
            metrics = await hedera_client.fetch_all_metrics()

            inserted = 0
            for metric in metrics:
                await self.onchain_repo.upsert_metric(metric)
                inserted += 1
        finally:
            await hedera_client.close()

        return {
            "status": "collected",
            "source": "hedera_mirror_node",
            "symbol": symbol,
            "metrics_upserted": inserted,
        }

    # ── Sentiment: Fear & Greed Index ────────────────────────
    async def collect_fear_greed(self, symbol: str = "HBAR") -> dict:
        """Fetch the crypto Fear & Greed Index and store as sentiment."""
        fear_greed_client = FearGreedClient()
        try:
            entry = await fear_greed_client.fetch_current()

            if entry:
                await self.sentiment_repo.upsert_sentiment(entry)
                return {
                    "status": "collected",
                    "source": "fear_greed_index",
                    "sentiment_score": entry["sentiment_score"],
                    "classification": entry["keywords"][0] if entry["keywords"] else "unknown",
                }

            return {"status": "no_data", "source": "fear_greed_index"}
        finally:
            await fear_greed_client.close()

    # ── Sentiment: News (CryptoPanic) ────────────────────────
    async def collect_news_sentiment(self, symbol: str = "HBAR") -> dict:
        """Fetch news sentiment from CryptoPanic and store."""
        news_client = NewsClient()
        try:
            entry = await news_client.fetch_news_sentiment(symbol)

            if entry:
                await self.sentiment_repo.upsert_sentiment(entry)
                return {
                    "status": "collected",
                    "source": "cryptopanic",
                    "sentiment_score": entry["sentiment_score"],
                    "articles": entry["volume"],
                }

            return {"status": "skipped", "source": "cryptopanic", "reason": "no API key or no data"}
        finally:
            await news_client.close()

    # ── External: BTC dominance ─────────────────────────────
    async def collect_btc_dominance(self) -> dict:
        """Fetch BTC dominance from CoinGecko and store as an external signal."""
        client = BtcDominanceClient()
        try:
            entry = await client.fetch_current()
            if entry:
                await self.external_repo.insert_signal(entry)
                return {
                    "status": "collected",
                    "source": entry["source"],
                    "signal_type": entry["signal_type"],
                    "value": entry["value"],
                    "unit": entry.get("unit"),
                }
            return {"status": "no_data", "source": "coingecko"}
        finally:
            await client.close()

    # ── External: macro signals ─────────────────────────────
    async def collect_macro_signals(self) -> dict:
        """Fetch macro proxy signals from public FRED CSV endpoints."""
        client = MacroClient()
        try:
            entries = await client.fetch_current()
            stored = 0
            for entry in entries:
                await self.external_repo.insert_signal(entry)
                stored += 1
            return {
                "status": "collected" if stored > 0 else "no_data",
                "source": "fred",
                "signals_upserted": stored,
            }
        finally:
            await client.close()

    # ── Full Collection Job ──────────────────────────────────
    async def collect_all(self, symbol: str = "HBAR/USDT") -> dict:
        """Run all collectors for a given symbol."""
        base_symbol = symbol.split("/")[0]  # e.g. "HBAR"

        results = {}
        errors = []

        # Market data
        try:
            results["market"] = await self.collect_market_data(symbol)
        except Exception as exc:
            logger.error("Market collection failed: %s", exc)
            errors.append({"source": "market", "error": str(exc)})

        # On-chain metrics
        try:
            results["onchain"] = await self.collect_onchain_metrics(base_symbol)
        except Exception as exc:
            logger.error("On-chain collection failed: %s", exc)
            errors.append({"source": "onchain", "error": str(exc)})

        # Fear & Greed
        try:
            results["fear_greed"] = await self.collect_fear_greed(base_symbol)
        except Exception as exc:
            logger.error("Fear & Greed collection failed: %s", exc)
            errors.append({"source": "fear_greed", "error": str(exc)})

        # News sentiment
        try:
            results["news"] = await self.collect_news_sentiment(base_symbol)
        except Exception as exc:
            logger.error("News sentiment collection failed: %s", exc)
            errors.append({"source": "news", "error": str(exc)})

        # BTC dominance
        try:
            results["btc_dominance"] = await self.collect_btc_dominance()
        except Exception as exc:
            logger.error("BTC dominance collection failed: %s", exc)
            errors.append({"source": "btc_dominance", "error": str(exc)})

        # Macro signals
        try:
            results["macro"] = await self.collect_macro_signals()
        except Exception as exc:
            logger.error("Macro collection failed: %s", exc)
            errors.append({"source": "macro", "error": str(exc)})

        if errors:
            results["errors"] = errors

        results["collected_at"] = datetime.now(timezone.utc).isoformat()
        return results

    # ── Query helpers (delegate to repos) ────────────────────
    async def get_market_data(
        self, symbol: str, timeframe: str = "1h", limit: int = 100
    ) -> list[dict]:
        return await self.market_repo.get_candles(symbol, timeframe, limit=limit)

    async def get_onchain_data(self, symbol: str, limit: int = 100) -> list[dict]:
        return await self.onchain_repo.get_metrics(symbol, limit=limit)

    async def get_sentiment_data(self, symbol: str, limit: int = 100) -> list[dict]:
        return await self.sentiment_repo.get_sentiment(symbol, limit=limit)

    async def get_external_signals(self, symbol: str, signal_type: str | None = None, limit: int = 100) -> list[dict]:
        return await self.external_repo.get_signals(symbol, signal_type=signal_type, limit=limit)
