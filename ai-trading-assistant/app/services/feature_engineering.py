"""
Feature Engineering Service
Reads raw market / on-chain / sentiment data and computes a full
feature vector using technical indicators, sentiment, and time features.
Stores results in the features collection with incremental logic.
"""
import structlog
from datetime import datetime, timezone
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.repositories.market_data_repo import MarketDataRepository
from app.repositories.onchain_metrics_repo import OnchainMetricsRepository
from app.repositories.sentiment_data_repo import SentimentDataRepository
from app.repositories.features_repo import FeaturesRepository
from app.services.indicators import (
    compute_rsi,
    compute_macd,
    compute_bollinger,
    compute_volatility,
    compute_volume_features,
    compute_lag_features,
    compute_time_features,
    compute_atr,
    compute_stochastic,
    compute_roc,
    compute_adx,
    compute_autocorrelation,
    compute_price_action,
)

logger = structlog.get_logger(__name__)

# Minimum candles needed for the slowest indicator (MACD 26+9)
MIN_CANDLES = 40


class FeatureEngineeringService:
    """Compute and persist feature vectors from raw data."""

    FEATURE_SET_VERSION = "v3"

    def __init__(self, db: AsyncIOMotorDatabase):
        self.market_repo = MarketDataRepository(db)
        self.onchain_repo = OnchainMetricsRepository(db)
        self.sentiment_repo = SentimentDataRepository(db)
        self.features_repo = FeaturesRepository(db)

    # ── Main computation pipeline ────────────────────────────

    async def compute_features(
        self,
        symbol: str,
        timeframe: str = "1h",
        lookback: int = 100,
        force: bool = False,
    ) -> dict:
        """
        Build feature vectors from raw candle data.

        Incremental logic:
        - If `force=False`, checks the last computed timestamp and only
          processes candles newer than that.
        - If `force=True`, recomputes for all available candles.

        For each candle timestamp, we compute a full feature vector using
        a rolling window of closes/volumes up to that point.
        """
        logger.info(" Computing features for %s (%s) [lookback=%d]", symbol, timeframe, lookback)

        # ── 1. Fetch raw candle data (sorted descending → reverse) ───
        candles = await self.market_repo.get_candles(symbol, timeframe, limit=lookback)
        if len(candles) < MIN_CANDLES:
            return {
                "status": "insufficient_data",
                "symbol": symbol,
                "timeframe": timeframe,
                "candles_available": len(candles),
                "candles_required": MIN_CANDLES,
            }

        # Reverse to chronological order (oldest first)
        candles = list(reversed(candles))
        closes = [c["close"] for c in candles]
        volumes = [c["volume"] for c in candles]
        highs = [c.get("high", c["close"]) for c in candles]
        lows = [c.get("low", c["close"]) for c in candles]

        # ── 2. Incremental check ────────────────────────────────
        last_ts = None
        if not force:
            last_ts = await self.features_repo.get_last_computed_timestamp(symbol, timeframe)

        # ── 3. Fetch supplementary data (sentiment + on-chain) ──
        base_symbol = symbol.split("/")[0]
        sentiment = await self._get_latest_sentiment(base_symbol)
        onchain = await self._get_latest_onchain(base_symbol)

        # ── 4. Compute features for each eligible candle ────────
        computed = 0
        skipped = 0

        # We need at least MIN_CANDLES of history before we can compute
        for i in range(MIN_CANDLES - 1, len(candles)):
            candle = candles[i]
            candle_ts = candle["timestamp"]

            # Skip if already computed (incremental)
            if last_ts and candle_ts <= last_ts:
                skipped += 1
                continue

            # Slice the closes/volumes up to (and including) this candle
            closes_window = closes[: i + 1]
            volumes_window = volumes[: i + 1]
            highs_window = highs[: i + 1]
            lows_window = lows[: i + 1]

            # Compute all indicator groups
            features = self._compute_all_indicators(
                closes_window, volumes_window, highs_window, lows_window, candle_ts
            )

            # Merge sentiment + on-chain (same values for all candles)
            features.update(sentiment)
            features.update(onchain)

            # Persist
            feature_doc = {
                "timestamp": candle_ts,
                "symbol": symbol,
                "timeframe": timeframe,
                "feature_set_version": self.FEATURE_SET_VERSION,
                "features": features,
                "created_at": datetime.now(timezone.utc),
            }
            await self.features_repo.upsert_features(feature_doc)
            computed += 1

        logger.info(
            "   Features computed: %d new, %d skipped (already existed)",
            computed, skipped,
        )

        return {
            "status": "completed",
            "symbol": symbol,
            "timeframe": timeframe,
            "features_computed": computed,
            "features_skipped": skipped,
            "version": self.FEATURE_SET_VERSION,
        }

    async def compute_batch(
        self,
        symbol: str,
        timeframes: list[str],
        lookback: int = 100,
    ) -> dict:
        """Compute features across multiple timeframes."""
        results = {}
        for tf in timeframes:
            results[tf] = await self.compute_features(symbol, tf, lookback)
        return {"symbol": symbol, "results": results}

    # ── Indicator computation ────────────────────────────────

    def _compute_all_indicators(
        self,
        closes: list[float],
        volumes: list[float],
        highs: list[float],
        lows: list[float],
        timestamp: datetime,
    ) -> dict[str, float | None]:
        """Compute all 13 indicator groups and merge into a flat dict."""
        features: dict[str, float | None] = {}

        # 1. RSI
        rsi = compute_rsi(closes, period=14)
        features["rsi_14"] = rsi

        # 2. MACD
        macd = compute_macd(closes, fast=12, slow=26, signal_period=9)
        features.update(macd)

        # 3. Bollinger Bands
        bb = compute_bollinger(closes, period=20, num_std=2.0)
        features.update(bb)

        # 4. Volatility
        features["volatility_20"] = compute_volatility(closes, period=20)

        # 5. Volume features
        vol = compute_volume_features(volumes, sma_period=20)
        features.update(vol)

        # 6. Lag features / returns
        lag = compute_lag_features(closes)
        features.update(lag)

        # 7. Time-based features
        time_feats = compute_time_features(timestamp)
        features.update(time_feats)

        # 8. ATR
        features["atr_14"] = compute_atr(highs, lows, closes, period=14)

        # ─── PHASE 2 WEEK 5: ADVANCED FEATURES ───────────────────
        
        # 9. Stochastic Oscillator (momentum)
        stoch = compute_stochastic(closes, highs, lows, period=14, smooth_k=3)
        features.update(stoch)

        # 10. Rate of Change (ROC) — momentum
        features["roc_12"] = compute_roc(closes, period=12)

        # 11. ADX (Average Directional Index) — trend strength
        features["adx_14"] = compute_adx(highs, lows, closes, period=14)

        # 12. Autocorrelation of returns — pattern persistence
        returns = []
        if len(closes) >= 2:
            for i in range(1, len(closes)):
                ret = (closes[i] - closes[i-1]) / closes[i-1] if closes[i-1] != 0 else 0
                returns.append(ret)
        features["autocorr_lag1"] = compute_autocorrelation(returns, lag=1) if len(returns) >= 2 else None

        # 13. Price Action features
        pa = compute_price_action(closes, highs, lows, period=20)
        features.update(pa)

        return features

    # ── Supplementary data helpers ───────────────────────────

    async def _get_latest_sentiment(self, symbol: str) -> dict[str, float | None]:
        """Get the latest sentiment data for enrichment."""
        try:
            records = await self.sentiment_repo.get_sentiment(symbol, limit=1)
            if records:
                return {
                    "sentiment_score": records[0].get("sentiment_score", 0.0),
                    "sentiment_volume": records[0].get("volume", 0),
                }
        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.warning("Could not fetch sentiment: %s", exc)
        return {"sentiment_score": None, "sentiment_volume": None}

    async def _get_latest_onchain(self, symbol: str) -> dict[str, float | None]:
        """Get the latest on-chain metrics for enrichment."""
        try:
            supply = await self.onchain_repo.get_metrics(
                symbol, metric_type="network_supply", limit=1
            )
            activity = await self.onchain_repo.get_metrics(
                symbol, metric_type="transaction_activity", limit=1
            )
            return {
                "onchain_supply": supply[0]["value"] if supply else None,
                "onchain_activity": activity[0]["value"] if activity else None,
            }
        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.warning("Could not fetch on-chain data: %s", exc)
        return {"onchain_supply": None, "onchain_activity": None}

    # ── Query helpers ────────────────────────────────────────

    async def get_latest_features(self, symbol: str, timeframe: str = "1h") -> dict | None:
        return await self.features_repo.get_latest(symbol, timeframe)

    async def get_features_history(
        self, symbol: str, timeframe: str = "1h", limit: int = 50
    ) -> list[dict]:
        return await self.features_repo.get_features(symbol, timeframe, limit=limit)

    async def get_computation_status(
        self, symbol: str, timeframes: list[str] | None = None
    ) -> dict:
        status = await self.features_repo.get_computation_status(symbol, timeframes)
        return {"symbol": symbol, "status": status}
