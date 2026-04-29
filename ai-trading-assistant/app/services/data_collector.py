"""
Data Collector Service
Fetches market (OHLCV), on-chain (Hedera Mirror Node), and sentiment data
from real external sources and persists them via repositories.
"""
import structlog
from datetime import datetime, timezone
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.config import settings
from app.repositories.market_data_repo import MarketDataRepository
from app.repositories.onchain_metrics_repo import OnchainMetricsRepository
from app.repositories.sentiment_data_repo import SentimentDataRepository
from app.services.data_sources.market_client import MarketClient
from app.services.data_sources.hedera_client import HederaClient
from app.services.data_sources.fear_greed_client import FearGreedClient
from app.services.data_sources.news_client import NewsClient
from app.utils.circuit_breaker import global_circuit_breaker

logger = structlog.get_logger(__name__)


class DataCollectorService:
    """Orchestrates data ingestion from multiple real sources."""

    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.market_repo = MarketDataRepository(db)
        self.onchain_repo = OnchainMetricsRepository(db)
        self.sentiment_repo = SentimentDataRepository(db)
        self.hedera_client = HederaClient()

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
            global_circuit_breaker.check("binance")
            candles = await market_client.fetch_ohlcv(symbol, timeframe, limit)

            inserted = 0
            for candle in candles:
                await self.market_repo.upsert_candle(candle)
                inserted += 1
            global_circuit_breaker.record_success("binance")
        except Exception as exc:
            global_circuit_breaker.record_failure("binance")
            raise exc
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
        try:
            global_circuit_breaker.check("hedera_mirror")
            metrics = await self.hedera_client.fetch_all_metrics()

            inserted = 0
            for metric in metrics:
                await self.onchain_repo.upsert_metric(metric)
                inserted += 1
            global_circuit_breaker.record_success("hedera_mirror")
        except Exception as exc:
            global_circuit_breaker.record_failure("hedera_mirror")
            raise exc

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
            global_circuit_breaker.check("fear_greed")
            entry = await fear_greed_client.fetch_current()

            if entry:
                await self.sentiment_repo.upsert_sentiment(entry)
                global_circuit_breaker.record_success("fear_greed")
                return {
                    "status": "collected",
                    "source": "fear_greed_index",
                    "sentiment_score": entry["sentiment_score"],
                    "classification": entry["keywords"][0] if entry["keywords"] else "unknown",
                }

            global_circuit_breaker.record_success("fear_greed")
            return {"status": "no_data", "source": "fear_greed_index"}
        except Exception as exc:
            global_circuit_breaker.record_failure("fear_greed")
            raise exc
        finally:
            await fear_greed_client.close()

    # ── Sentiment: News (CryptoPanic) ────────────────────────
    async def collect_news_sentiment(self, symbol: str = "HBAR") -> dict:
        """Fetch news sentiment from CryptoPanic and store."""
        news_client = NewsClient()
        try:
            global_circuit_breaker.check("cryptopanic")
            entry = await news_client.fetch_news_sentiment(symbol)

            if entry:
                await self.sentiment_repo.upsert_sentiment(entry)
                global_circuit_breaker.record_success("cryptopanic")
                return {
                    "status": "collected",
                    "source": "cryptopanic",
                    "sentiment_score": entry["sentiment_score"],
                    "articles": entry["volume"],
                }

            global_circuit_breaker.record_success("cryptopanic")
            return {"status": "skipped", "source": "cryptopanic", "reason": "no API key or no data"}
        except Exception as exc:
            global_circuit_breaker.record_failure("cryptopanic")
            raise exc
        finally:
            await news_client.close()

    # ── Full Collection Job ──────────────────────────────────
    async def collect_all(self, symbol: str = "HBAR/USDT") -> dict:
        """Run all collectors for a given symbol in parallel."""
        import asyncio
        base_symbol = symbol.split("/")[0]  # e.g. "HBAR"

        results = {}
        errors = []

        gathered_results = await asyncio.gather(
            self.collect_market_data(symbol),
            self.collect_onchain_metrics(base_symbol),
            self.collect_fear_greed(base_symbol),
            self.collect_news_sentiment(base_symbol),
            return_exceptions=True,
        )

        sources = ["market", "onchain", "fear_greed", "news"]
        
        for source, res in zip(sources, gathered_results):
            if isinstance(res, Exception):
                logger.error("%s collection failed: %s", source.capitalize(), res)
                errors.append({"source": source, "error": str(res)})
            else:
                results[source] = res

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

    async def close(self) -> None:
        """Close background clients."""
        try:
            await self.hedera_client.close()
        except Exception as exc:
            logger.warning("Failed to close hedera client: %s", exc)
