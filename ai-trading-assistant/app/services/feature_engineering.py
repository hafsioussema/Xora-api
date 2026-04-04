"""
Feature Engineering Service
Reads raw market / on-chain / sentiment data and computes a full
feature vector using technical indicators, sentiment, and time features.
Stores results in the features collection with incremental logic.
"""
import logging
import math
from datetime import datetime, timezone
from bisect import bisect_right
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.repositories.market_data_repo import MarketDataRepository
from app.repositories.onchain_metrics_repo import OnchainMetricsRepository
from app.repositories.external_signals_repo import ExternalSignalsRepository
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
from app.services.market_regime import MarketRegimeDetector

logger = logging.getLogger(__name__)

# Minimum candles needed for the slowest indicator (MACD 26+9)
MIN_CANDLES = 40


class FeatureEngineeringService:
    """Compute and persist feature vectors from raw data."""

    FEATURE_SET_VERSION = "v6"

    def __init__(self, db: AsyncIOMotorDatabase):
        self.market_repo = MarketDataRepository(db)
        self.onchain_repo = OnchainMetricsRepository(db)
        self.external_repo = ExternalSignalsRepository(db)
        self.sentiment_repo = SentimentDataRepository(db)
        self.features_repo = FeaturesRepository(db)
        self.regime_detector = MarketRegimeDetector()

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
        logger.info("🔧 Computing features for %s (%s) [lookback=%d]", symbol, timeframe, lookback)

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

        # ── 3. Fetch supplementary data series (as-of timestamp to avoid leakage) ──
        base_symbol = symbol.split("/")[0]
        latest_candle_ts = candles[-1]["timestamp"]
        enrichment_series = await self._get_enrichment_series_asof(
            symbol=base_symbol,
            end=latest_candle_ts,
            lookback=lookback,
        )
        benchmark_series = await self._get_benchmark_series(
            timeframe=timeframe,
            end=latest_candle_ts,
            lookback=lookback,
        )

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
            features.update(
                self._compute_market_correlation_features(
                    candles=candles[: i + 1],
                    benchmark_series=benchmark_series,
                )
            )

            # Merge external, sentiment, and on-chain signals using values known at candle time.
            features.update(self._lookup_enrichment_asof(candle_ts, enrichment_series))
            features.update(self._compute_regime_features(candles[: i + 1]))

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
            "  ✅ Features computed: %d new, %d skipped (already existed)",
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

        # 14. Multi-horizon momentum (proxy for multi-timeframe momentum)
        features.update(self._compute_multi_horizon_momentum_features(closes))

        # 15. RSI divergence features
        features.update(self._compute_rsi_divergence_features(closes, rsi))

        # 16. Volatility clustering features
        features.update(self._compute_volatility_clustering_features(closes))

        return features

    @staticmethod
    def _compute_multi_horizon_momentum_features(closes: list[float]) -> dict[str, float | None]:
        horizons = (3, 6, 12, 24)
        features: dict[str, float | None] = {}

        values: list[float] = []
        for h in horizons:
            key = f"momentum_{h}"
            if len(closes) <= h or closes[-(h + 1)] == 0:
                features[key] = None
                continue
            mom = (closes[-1] - closes[-(h + 1)]) / closes[-(h + 1)]
            features[key] = mom
            values.append(mom)

        if values:
            features["momentum_mtf_composite"] = sum(values) / len(values)
            features["momentum_mtf_dispersion"] = max(values) - min(values)
        else:
            features["momentum_mtf_composite"] = None
            features["momentum_mtf_dispersion"] = None

        return features

    def _compute_rsi_divergence_features(self, closes: list[float], latest_rsi: float | None) -> dict[str, float | None]:
        if len(closes) < 30 or latest_rsi is None:
            return {
                "rsi_divergence_score": None,
                "rsi_divergence_bullish": None,
                "rsi_divergence_bearish": None,
                "rsi_momentum_delta": None,
            }

        lookback = 14
        if len(closes) <= lookback or closes[-(lookback + 1)] == 0:
            return {
                "rsi_divergence_score": None,
                "rsi_divergence_bullish": None,
                "rsi_divergence_bearish": None,
                "rsi_momentum_delta": None,
            }

        rsi_then = compute_rsi(closes[:-lookback], period=14)
        if rsi_then is None:
            return {
                "rsi_divergence_score": None,
                "rsi_divergence_bullish": None,
                "rsi_divergence_bearish": None,
                "rsi_momentum_delta": None,
            }

        price_delta = (closes[-1] - closes[-(lookback + 1)]) / closes[-(lookback + 1)]
        rsi_delta = (latest_rsi - rsi_then) / 100.0

        divergence_score = rsi_delta - price_delta
        bullish = 1.0 if (price_delta < 0 and rsi_delta > 0) else 0.0
        bearish = 1.0 if (price_delta > 0 and rsi_delta < 0) else 0.0

        return {
            "rsi_divergence_score": divergence_score,
            "rsi_divergence_bullish": bullish,
            "rsi_divergence_bearish": bearish,
            "rsi_momentum_delta": rsi_delta,
        }

    def _compute_volatility_clustering_features(self, closes: list[float]) -> dict[str, float | None]:
        returns = self._compute_returns(closes)
        if len(returns) < 30:
            return {
                "vol_cluster_ratio_10_30": None,
                "vol_of_vol_20": None,
                "abs_ret_autocorr_lag1": None,
            }

        short_window = returns[-10:]
        long_window = returns[-30:]
        short_std = self._std(short_window)
        long_std = self._std(long_window)
        ratio = (short_std / long_std) if long_std and long_std > 0 else None

        rolling_vols: list[float] = []
        vol_window = 20
        if len(returns) >= vol_window + 5:
            for i in range(vol_window, len(returns) + 1):
                rolling_vols.append(self._std(returns[i - vol_window:i]))
        vol_of_vol = self._std(rolling_vols[-20:]) if len(rolling_vols) >= 5 else None

        abs_returns = [abs(r) for r in returns]
        abs_ret_autocorr = compute_autocorrelation(abs_returns, lag=1) if len(abs_returns) >= 3 else None

        return {
            "vol_cluster_ratio_10_30": ratio,
            "vol_of_vol_20": vol_of_vol,
            "abs_ret_autocorr_lag1": abs_ret_autocorr,
        }

    async def _get_benchmark_series(
        self,
        *,
        timeframe: str,
        end: datetime,
        lookback: int,
    ) -> dict[str, dict[datetime, float]]:
        symbols = ["BTC/USDT", "ETH/USDT"]
        out: dict[str, dict[datetime, float]] = {}
        for sym in symbols:
            rows = await self.market_repo.get_candles(
                symbol=sym,
                timeframe=timeframe,
                end=end,
                limit=max(lookback * 2, 200),
            )
            mapping: dict[datetime, float] = {}
            for row in reversed(rows or []):
                ts = row.get("timestamp")
                close = row.get("close")
                if isinstance(ts, datetime) and close is not None:
                    try:
                        mapping[self._normalize_ts(ts)] = float(close)
                    except (TypeError, ValueError):
                        continue
            out[sym] = mapping
        return out

    def _compute_market_correlation_features(
        self,
        *,
        candles: list[dict],
        benchmark_series: dict[str, dict[datetime, float]],
    ) -> dict[str, float | None]:
        if len(candles) < 25:
            return {
                "corr_btc_20": None,
                "corr_market_20": None,
                "beta_btc_20": None,
            }

        asset_pairs: list[tuple[datetime, float]] = []
        for row in candles[-60:]:
            ts = row.get("timestamp")
            close = row.get("close")
            if not isinstance(ts, datetime) or close is None:
                continue
            try:
                asset_pairs.append((self._normalize_ts(ts), float(close)))
            except (TypeError, ValueError):
                continue

        if len(asset_pairs) < 25:
            return {
                "corr_btc_20": None,
                "corr_market_20": None,
                "beta_btc_20": None,
            }

        asset_returns: list[float] = []
        btc_returns: list[float] = []
        market_returns: list[float] = []

        btc_map = benchmark_series.get("BTC/USDT") or {}
        eth_map = benchmark_series.get("ETH/USDT") or {}

        for i in range(1, len(asset_pairs)):
            prev_ts, prev_close = asset_pairs[i - 1]
            ts, close = asset_pairs[i]
            if prev_close == 0:
                continue
            asset_ret = (close - prev_close) / prev_close

            btc_prev = btc_map.get(prev_ts)
            btc_now = btc_map.get(ts)
            eth_prev = eth_map.get(prev_ts)
            eth_now = eth_map.get(ts)

            if btc_prev is None or btc_now is None or btc_prev == 0:
                continue

            btc_ret = (btc_now - btc_prev) / btc_prev
            market_bucket = [btc_ret]
            if eth_prev is not None and eth_now is not None and eth_prev != 0:
                market_bucket.append((eth_now - eth_prev) / eth_prev)

            asset_returns.append(asset_ret)
            btc_returns.append(btc_ret)
            market_returns.append(sum(market_bucket) / len(market_bucket))

        if len(asset_returns) < 20:
            return {
                "corr_btc_20": None,
                "corr_market_20": None,
                "beta_btc_20": None,
            }

        a20 = asset_returns[-20:]
        b20 = btc_returns[-20:]
        m20 = market_returns[-20:]
        corr_btc = self._corr(a20, b20)
        corr_market = self._corr(a20, m20)
        beta_btc = self._beta(a20, b20)

        return {
            "corr_btc_20": corr_btc,
            "corr_market_20": corr_market,
            "beta_btc_20": beta_btc,
        }

    @staticmethod
    def _compute_returns(values: list[float]) -> list[float]:
        out: list[float] = []
        for i in range(1, len(values)):
            prev = values[i - 1]
            if prev == 0:
                continue
            out.append((values[i] - prev) / prev)
        return out

    @staticmethod
    def _std(values: list[float]) -> float:
        if len(values) < 2:
            return 0.0
        mu = sum(values) / len(values)
        var = sum((v - mu) ** 2 for v in values) / len(values)
        return math.sqrt(max(var, 0.0))

    def _corr(self, x: list[float], y: list[float]) -> float | None:
        if len(x) != len(y) or len(x) < 2:
            return None
        x_mu = sum(x) / len(x)
        y_mu = sum(y) / len(y)
        cov = sum((a - x_mu) * (b - y_mu) for a, b in zip(x, y)) / len(x)
        x_std = self._std(x)
        y_std = self._std(y)
        if x_std == 0 or y_std == 0:
            return None
        return max(-1.0, min(1.0, cov / (x_std * y_std)))

    def _beta(self, asset_returns: list[float], market_returns: list[float]) -> float | None:
        if len(asset_returns) != len(market_returns) or len(asset_returns) < 2:
            return None
        m_mu = sum(market_returns) / len(market_returns)
        variance = sum((m - m_mu) ** 2 for m in market_returns) / len(market_returns)
        if variance == 0:
            return None
        a_mu = sum(asset_returns) / len(asset_returns)
        covariance = sum((a - a_mu) * (m - m_mu) for a, m in zip(asset_returns, market_returns)) / len(asset_returns)
        return covariance / variance

    # ── Supplementary data helpers ───────────────────────────

    @staticmethod
    def _normalize_ts(value: datetime) -> datetime:
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    async def _get_enrichment_series_asof(
        self,
        symbol: str,
        end: datetime,
        lookback: int,
    ) -> dict[str, tuple[list[datetime], list[float | None]]]:
        """Load enrichment time series up to `end` for as-of lookups inside the feature loop."""
        cap = max(500, lookback * 3)

        sentiment_records = await self.sentiment_repo.get_sentiment(
            symbol,
            end=end,
            limit=cap,
        )
        supply_records = await self.onchain_repo.get_metrics(
            symbol,
            metric_type="network_supply",
            end=end,
            limit=cap,
        )
        activity_records = await self.onchain_repo.get_metrics(
            symbol,
            metric_type="transaction_activity",
            end=end,
            limit=cap,
        )
        btc_dominance_records = await self.external_repo.get_signals(
            symbol="BTC",
            signal_type="btc_dominance",
            end=end,
            limit=cap,
        )
        macro_risk_records = await self.external_repo.get_signals(
            symbol="GLOBAL",
            signal_type="macro_risk_score",
            end=end,
            limit=cap,
        )
        vix_records = await self.external_repo.get_signals(
            symbol="GLOBAL",
            signal_type="vix",
            end=end,
            limit=cap,
        )
        dxy_records = await self.external_repo.get_signals(
            symbol="GLOBAL",
            signal_type="dxy",
            end=end,
            limit=cap,
        )
        us10y_records = await self.external_repo.get_signals(
            symbol="GLOBAL",
            signal_type="us10y",
            end=end,
            limit=cap,
        )
        fed_funds_records = await self.external_repo.get_signals(
            symbol="GLOBAL",
            signal_type="fed_funds",
            end=end,
            limit=cap,
        )
        us2y_records = await self.external_repo.get_signals(
            symbol="GLOBAL",
            signal_type="us2y",
            end=end,
            limit=cap,
        )

        return {
            "sentiment_score": self._build_series(sentiment_records, "sentiment_score"),
            "sentiment_volume": self._build_series(sentiment_records, "volume"),
            "onchain_supply": self._build_series(supply_records, "value"),
            "onchain_activity": self._build_series(activity_records, "value"),
            "btc_dominance": self._build_series(btc_dominance_records, "value"),
            "macro_risk_score": self._build_series(macro_risk_records, "value"),
            "macro_vix": self._build_series(vix_records, "value"),
            "macro_dxy": self._build_series(dxy_records, "value"),
            "macro_us10y": self._build_series(us10y_records, "value"),
            "macro_fed_funds": self._build_series(fed_funds_records, "value"),
            "macro_us2y": self._build_series(us2y_records, "value"),
        }

    def _build_series(
        self,
        records: list[dict],
        field: str,
    ) -> tuple[list[datetime], list[float | None]]:
        timestamps: list[datetime] = []
        values: list[float | None] = []

        # Repos return descending; convert to ascending for bisect lookups.
        for rec in reversed(records or []):
            ts = rec.get("timestamp")
            if not isinstance(ts, datetime):
                continue
            timestamps.append(self._normalize_ts(ts))
            raw = rec.get(field)
            if raw is None:
                values.append(None)
            else:
                try:
                    values.append(float(raw))
                except (TypeError, ValueError):
                    values.append(None)

        return timestamps, values

    def _lookup_series_asof(
        self,
        ts: datetime,
        series: tuple[list[datetime], list[float | None]],
    ) -> float | None:
        stamps, values = series
        if not stamps:
            return None
        idx = bisect_right(stamps, self._normalize_ts(ts)) - 1
        if idx < 0:
            return None
        return values[idx]

    def _lookup_series_prior(
        self,
        ts: datetime,
        series: tuple[list[datetime], list[float | None]],
        shift: int = 1,
    ) -> float | None:
        stamps, values = series
        if not stamps:
            return None
        idx = bisect_right(stamps, self._normalize_ts(ts)) - 1 - max(1, int(shift))
        if idx < 0:
            return None
        return values[idx]

    def _lookup_enrichment_asof(
        self,
        ts: datetime,
        enrichment_series: dict[str, tuple[list[datetime], list[float | None]]],
    ) -> dict[str, float | None]:
        sentiment_score = self._lookup_series_asof(ts, enrichment_series["sentiment_score"])
        sentiment_volume = self._lookup_series_asof(ts, enrichment_series["sentiment_volume"])
        btc_dominance = self._lookup_series_asof(ts, enrichment_series["btc_dominance"])
        macro_risk_score = self._lookup_series_asof(ts, enrichment_series["macro_risk_score"])
        macro_vix = self._lookup_series_asof(ts, enrichment_series["macro_vix"])
        macro_dxy = self._lookup_series_asof(ts, enrichment_series["macro_dxy"])
        macro_us10y = self._lookup_series_asof(ts, enrichment_series["macro_us10y"])
        macro_fed_funds = self._lookup_series_asof(ts, enrichment_series["macro_fed_funds"])
        macro_us2y = self._lookup_series_asof(ts, enrichment_series["macro_us2y"])

        btc_dominance_prev = self._lookup_series_prior(ts, enrichment_series["btc_dominance"], shift=1)
        macro_risk_prev = self._lookup_series_prior(ts, enrichment_series["macro_risk_score"], shift=1)

        btc_dominance_change = None
        if btc_dominance is not None and btc_dominance_prev not in (None, 0):
            btc_dominance_change = (btc_dominance - btc_dominance_prev) / btc_dominance_prev

        macro_yield_curve = None
        if macro_us10y is not None and macro_us2y is not None:
            macro_yield_curve = macro_us10y - macro_us2y

        macro_risk_momentum = None
        if macro_risk_score is not None and macro_risk_prev is not None:
            macro_risk_momentum = macro_risk_score - macro_risk_prev

        external_risk_score = None
        if sentiment_score is not None or btc_dominance is not None or macro_risk_score is not None:
            components: list[float] = []
            if sentiment_score is not None:
                components.append(max(-1.0, min(1.0, float(sentiment_score))))
            if btc_dominance is not None:
                components.append(-max(-1.0, min(1.0, (float(btc_dominance) - 50.0) / 50.0)))
            if macro_risk_score is not None:
                components.append(-max(-1.0, min(1.0, float(macro_risk_score))))
            if components:
                external_risk_score = sum(components) / len(components)

        return {
            "sentiment_score": sentiment_score,
            "sentiment_volume": sentiment_volume,
            "onchain_supply": self._lookup_series_asof(ts, enrichment_series["onchain_supply"]),
            "onchain_activity": self._lookup_series_asof(ts, enrichment_series["onchain_activity"]),
            "btc_dominance_pct": btc_dominance,
            "btc_dominance_change_1": btc_dominance_change,
            "macro_risk_score": macro_risk_score,
            "macro_risk_momentum": macro_risk_momentum,
            "macro_vix": macro_vix,
            "macro_dxy": macro_dxy,
            "macro_us10y": macro_us10y,
            "macro_fed_funds": macro_fed_funds,
            "macro_us2y": macro_us2y,
            "macro_yield_curve_2s10s": macro_yield_curve,
            "external_risk_score": external_risk_score,
        }

    def _compute_regime_features(self, candles: list[dict]) -> dict[str, float | None]:
        regime_result = self.regime_detector.detect(candles)
        regime = regime_result.get("regime") if regime_result.get("status") == "detected" else None
        if not regime:
            return {
                "regime_volatility_score": None,
                "regime_trend_score": None,
                "regime_liquidity_score": None,
                "regime_volatility_low": None,
                "regime_volatility_medium": None,
                "regime_volatility_high": None,
                "regime_trend_market": None,
                "regime_range_market": None,
                "regime_liquidity_high": None,
                "regime_liquidity_low": None,
            }

        volatility = str(regime.get("volatility") or "medium")
        trend = str(regime.get("trend") or "range")
        liquidity = str(regime.get("liquidity") or "medium")
        scores = regime.get("scores") or {}

        return {
            "regime_volatility_score": scores.get("volatility"),
            "regime_trend_score": scores.get("trend"),
            "regime_liquidity_score": scores.get("liquidity"),
            "regime_volatility_low": 1.0 if volatility == "low" else 0.0,
            "regime_volatility_medium": 1.0 if volatility == "medium" else 0.0,
            "regime_volatility_high": 1.0 if volatility == "high" else 0.0,
            "regime_trend_market": 1.0 if trend == "trend" else 0.0,
            "regime_range_market": 1.0 if trend == "range" else 0.0,
            "regime_liquidity_high": 1.0 if liquidity == "high" else 0.0,
            "regime_liquidity_low": 1.0 if liquidity == "low" else 0.0,
        }

    async def _get_latest_sentiment(self, symbol: str) -> dict[str, float | None]:
        """Get the latest sentiment data for enrichment."""
        try:
            records = await self.sentiment_repo.get_sentiment(symbol, limit=1)
            if records:
                return {
                    "sentiment_score": records[0].get("sentiment_score", 0.0),
                    "sentiment_volume": records[0].get("volume", 0),
                }
        except Exception as exc:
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
        except Exception as exc:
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
