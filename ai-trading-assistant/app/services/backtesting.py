"""
Backtesting Service
Walk-forward backtesting engine that loads historical data,
simulates prediction-based trading, and produces structured reports.
"""
import structlog
import uuid
import itertools
from datetime import datetime, timezone
from typing import Any

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.repositories.backtests_repo import BacktestsRepository
from app.repositories.features_repo import FeaturesRepository
from app.repositories.predictions_repo import PredictionsRepository
from app.repositories.market_data_repo import MarketDataRepository
from app.services.backtest_metrics import (
    compute_trade_metrics,
    build_equity_curve,
    compute_sharpe_ratio,
    compute_sortino_ratio,
    compute_annualized_return,
    compute_confidence_reliability,
    generate_walk_forward_splits,
    validate_backtest_metrics,
)
from app.services.backtest_engine import simulate_trades_event_driven
from app.services.backtest_costs import CostModel
from app.services.backtest_reliability import compute_reliability_score
from app.services.indicators import (
    compute_rsi,
    compute_macd,
    compute_bollinger,
    compute_volume_features,
)
from app.services.indicator_predictor import IndicatorPredictor

logger = structlog.get_logger(__name__)


class BacktestingService:
    """Walk-forward backtesting with structured performance reports."""

    def __init__(self, db):
        self.backtests_repo = BacktestsRepository(db)
        self.features_repo = FeaturesRepository(db)
        self.predictions_repo = PredictionsRepository(db)
        self.market_repo = MarketDataRepository(db)
        self.cost_model = CostModel()

    # ── Main Backtest Runner ─────────────────────────────────

    async def run_backtest(
        self,
        user_id: str,
        strategy_name: str = "ml_prediction",
        symbol: str = "HBAR/USDT",
        timeframe: str = "1h",
        start_date: datetime | None = None,
        end_date: datetime | None = None,
        parameters: dict | None = None,
        walk_forward: bool = True,
    ) -> dict:
        """
        Execute a full backtest:
        1. Load historical predictions + prices
        2. Run walk-forward or simple simulation
        3. Compute performance metrics
        4. Store report in MongoDB
        """
        params = parameters or {}
        backtest_id = f"bt_{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}_{uuid.uuid4().hex[:6]}"
        now = datetime.now(timezone.utc)
        strict = params.get("backtest_mode", "assisted") == "strict"
        intrabar_seq = params.get("intrabar_sequence", "auto")
        fallback_used: list[str] = []

        logger.info(
            " Starting backtest %s: %s on %s (%s) [mode=%s]",
            backtest_id, strategy_name, symbol, timeframe,
            "strict" if strict else "assisted",
        )

        # Create pending record
        doc = {
            "backtest_id": backtest_id,
            "user_id": user_id,
            "strategy_name": strategy_name,
            "symbol": symbol,
            "timeframe": timeframe,
            "start_date": start_date or datetime(2020, 1, 1, tzinfo=timezone.utc),
            "end_date": end_date or now,
            "parameters": params,
            "results": {},
            "trades": [],
            "equity_curve": [],
            "backtest_mode": "strict" if strict else "assisted",
            "fallback_used": [],
            "status": "running",
            "created_at": now,
        }
        await self.backtests_repo.create_backtest(doc)

        try:
            # Load data
            predictions, prices = await self._load_data(
                symbol, timeframe, start_date, end_date, strict=strict,
                strategy_name=strategy_name,
                parameters=params,
                fallback_used=fallback_used,
            )

            if len(prices) < 10:
                msg = (
                    f"Insufficient market data: {len(prices)} candles (need >= 10). "
                    "Use 'Update Data' button to fetch candles from Binance first."
                )
                await self._mark_failed(backtest_id, user_id, msg)
                doc["status"] = "failed"
                doc["error_message"] = msg
                doc.pop("_id", None)
                return doc

            if len(predictions) < 10:
                await self._mark_failed(
                    backtest_id,
                    user_id,
                    f"Insufficient predictions: {len(predictions)} (need >= 10). "
                    "Ensure indicator data or ML models are available.",
                )
                doc["status"] = "failed"
                doc["error_message"] = f"Insufficient predictions: {len(predictions)}"
                doc.pop("_id", None)
                return doc

            initial_capital = params.get("initial_capital", 10000.0)
            stop_loss = params.get("stop_loss_pct", 2.0)
            take_profit = params.get("take_profit_pct", 5.0)
            min_conf = params.get("min_confidence", 0.6)
            fee_bps = params.get("fee_bps", 10.0)
            latency_ms = params.get("latency_ms", 0)
            position_sizing = params.get("position_sizing", "full")
            position_fraction = params.get("position_fraction", 0.1)

            # Dynamic costs: auto-compute spread/slippage if not explicitly set
            if "slippage_bps" not in params or params.get("slippage_bps", 0.0) == 0.0:
                vol_factor = self.cost_model.estimate_volatility_factor(prices)
                dynamic_costs = self.cost_model.get_costs(symbol, timeframe, vol_factor, fee_bps)
                slippage = dynamic_costs["slippage_bps"] + dynamic_costs["spread_bps"]
                results_cost_info = dynamic_costs
                logger.info(
                    "   Dynamic costs for %s/%s: spread=%.1f bps, slippage=%.1f bps, vol_factor=%.2f",
                    symbol, timeframe, dynamic_costs["spread_bps"],
                    dynamic_costs["slippage_bps"], vol_factor,
                )
            else:
                slippage = params.get("slippage_bps", 0.0)
                results_cost_info = None

            if walk_forward:
                results = self._run_walk_forward(
                    predictions, prices,
                    train_window=params.get("train_window", 80),
                    test_window=params.get("test_window", 20),
                    stop_loss_pct=stop_loss,
                    take_profit_pct=take_profit,
                    min_confidence=min_conf,
                    initial_capital=initial_capital,
                    slippage_bps=slippage,
                    fee_bps=fee_bps,
                    timeframe=timeframe,
                    intrabar_sequence=intrabar_seq,
                    latency_ms=latency_ms,
                    position_sizing=position_sizing,
                    position_fraction=position_fraction,
                )
                # Auto-fallback: if walk-forward produced 0 trades, retry with simple mode
                if results["metrics"].get("total_trades", 0) == 0:
                    if strict:
                        logger.info("   Strict mode: walk-forward produced 0 trades, no fallback")
                    else:
                        logger.warning("    Walk-forward produced 0 trades, falling back to simple mode")
                        fallback_used.append("walk_forward_to_simple")
                        results = self._run_simple(
                            predictions, prices,
                            stop_loss_pct=stop_loss,
                            take_profit_pct=take_profit,
                            min_confidence=min_conf,
                            initial_capital=initial_capital,
                            slippage_bps=slippage,
                            fee_bps=fee_bps,
                            timeframe=timeframe,
                            intrabar_sequence=intrabar_seq,
                            latency_ms=latency_ms,
                            position_sizing=position_sizing,
                            position_fraction=position_fraction,
                        )
            else:
                results = self._run_simple(
                    predictions, prices,
                    stop_loss_pct=stop_loss,
                    take_profit_pct=take_profit,
                    min_confidence=min_conf,
                    initial_capital=initial_capital,
                    slippage_bps=slippage,
                    fee_bps=fee_bps,
                    timeframe=timeframe,
                    intrabar_sequence=intrabar_seq,
                    latency_ms=latency_ms,
                    position_sizing=position_sizing,
                    position_fraction=position_fraction,
                )

            # Final fallback for sparse/neutral ML outputs: rebuild indicator predictions and rerun
            if results["metrics"].get("total_trades", 0) == 0 and strategy_name == "ml_prediction":
                if strict:
                    logger.info("   Strict mode: 0 trades with ML predictions, no indicator fallback")
                else:
                    indicator_preds = self._build_indicator_predictions(prices, symbol, timeframe)
                    if len(indicator_preds) >= 10:
                        logger.warning(
                            "    0 trades with ML predictions; retrying with indicator-derived predictions (%d)",
                            len(indicator_preds),
                        )
                        fallback_used.append("indicator_prediction_fallback")
                        results = self._run_simple(
                            indicator_preds,
                            prices,
                            stop_loss_pct=stop_loss,
                            take_profit_pct=take_profit,
                            min_confidence=min_conf,
                            initial_capital=initial_capital,
                            slippage_bps=slippage,
                            fee_bps=fee_bps,
                            timeframe=timeframe,
                            intrabar_sequence=intrabar_seq,
                            latency_ms=latency_ms,
                            position_sizing=position_sizing,
                            position_fraction=position_fraction,
                        )
                        results["metrics"]["signal_source"] = "indicator_fallback"

            # Validate results for realism
            validation_warnings = validate_backtest_metrics(results["metrics"])
            if validation_warnings:
                results["metrics"]["validation_warnings"] = validation_warnings
                logger.warning("    Backtest validation warnings: %s", ", ".join(validation_warnings))

            # Add cost info + reliability placeholder to results
            if results_cost_info:
                results["metrics"]["dynamic_costs"] = results_cost_info
                
            # Regime Stratification (F-07)
            if len(prices) >= 20 and results.get("trades"):
                from app.services.market_regime import MarketRegimeDetector
                detector = MarketRegimeDetector()
                regimes_stats = {"trend": {"count": 0, "win": 0, "loss": 0}, "range": {"count": 0, "win": 0, "loss": 0}}
                
                for t in results["trades"]:
                    entry_dt = t.get("entry_time")
                    if not entry_dt:
                        continue
                        
                    if isinstance(entry_dt, str):
                        try:
                            dt = datetime.fromisoformat(entry_dt.replace("Z", "+00:00"))
                            entry_epoch = int(dt.timestamp())
                        except:
                            continue
                    else:
                        entry_epoch = int(entry_dt.timestamp())
                        
                    idx = -1
                    for i, p in enumerate(prices):
                        p_ts = p.get("timestamp")
                        if not p_ts: continue
                        if isinstance(p_ts, str):
                            try:
                                ep = int(datetime.fromisoformat(p_ts.replace("Z", "+00:00")).timestamp())
                            except:
                                continue
                        else:
                            ep = int(p_ts.timestamp())
                        
                        if ep >= entry_epoch:
                            idx = i
                            break
                            
                    if idx >= 20:
                        regime_res = detector.detect(prices[idx-20:idx])
                        if regime_res.get("status") == "detected":
                            trend_status = regime_res.get("regime", {}).get("trend", "range")
                            regimes_stats[trend_status]["count"] += 1
                            if t.get("pnl_pct", 0) > 0:
                                regimes_stats[trend_status]["win"] += 1
                            else:
                                regimes_stats[trend_status]["loss"] += 1

                for k in regimes_stats:
                    c = regimes_stats[k]["count"]
                    regimes_stats[k]["win_rate"] = regimes_stats[k]["win"] / c if c > 0 else 0.0

                results["metrics"]["regime_analysis"] = regimes_stats

            # Store completed result
            update = {
                "status": "completed",
                "results": results["metrics"],
                "trades": results["trades"],
                "equity_curve": results["equity_curve"],
                "data_points_used": len(prices),
                "predictions_used": len(predictions),
                "backtest_mode": "strict" if strict else "assisted",
                "fallback_used": fallback_used,
                "completed_at": datetime.now(timezone.utc),
            }
            await self.backtests_repo.update_full(backtest_id, update, user_id=user_id)

            doc.update(update)
            logger.info(
                "   Backtest %s completed — %d trades, Sharpe=%.2f, WinRate=%.1f%%",
                backtest_id,
                results["metrics"].get("total_trades", 0),
                results["metrics"].get("sharpe_ratio", 0),
                results["metrics"].get("win_rate", 0) * 100,
            )
            doc.pop("_id", None)
            return doc

        except Exception as exc:
            logger.error("   Backtest %s failed: %s", backtest_id, exc, exc_info=True)
            await self._mark_failed(backtest_id, user_id, str(exc))
            doc["status"] = "failed"
            doc["error_message"] = str(exc)
            doc.pop("_id", None)
            return doc

    async def run_optimization(
        self,
        user_id: str,
        strategy_name: str = "ml_prediction",
        symbol: str = "HBAR/USDT",
        timeframe: str = "1h",
        start_date: datetime | None = None,
        end_date: datetime | None = None,
        stop_loss_pct_range: list[float] = [1.0, 2.0, 3.0],
        take_profit_pct_range: list[float] = [2.0, 5.0, 10.0],
        walk_forward: bool = True,
    ) -> dict:
        """Run grid-search optimization for multiple parameter combinations."""
        logger.info(f" Starting Grid Search Optimization for {symbol} on {timeframe}")
        
        # Load data once
        predictions, prices = await self._load_data(symbol, timeframe, start_date, end_date)
        if len(prices) < 10 or len(predictions) < 10:
             raise ValueError("Insufficient data for optimization. Min 10 bars required.")

        best_results = []
        combinations = list(itertools.product(stop_loss_pct_range, take_profit_pct_range))
        
        for sl, tp in combinations:
            if walk_forward:
                res = self._run_walk_forward(
                    predictions, prices,
                    train_window=200, test_window=50,
                    stop_loss_pct=sl, take_profit_pct=tp,
                    min_confidence=0.5, initial_capital=10000.0, slippage_bps=0.0, fee_bps=10.0, timeframe=timeframe
                )
            else:
                res = self._run_simple(
                    predictions, prices,
                    stop_loss_pct=sl, take_profit_pct=tp,
                    min_confidence=0.5, initial_capital=10000.0, slippage_bps=0.0, fee_bps=10.0, timeframe=timeframe
                )
            
            metrics = res["metrics"]
            best_results.append({
                "parameters": {"stop_loss_pct": sl, "take_profit_pct": tp},
                "metrics": {
                    "sharpe_ratio": metrics.get("sharpe_ratio", 0.0),
                    "total_return_pct": metrics.get("total_return_pct", 0.0),
                    "win_rate": metrics.get("win_rate", 0.0),
                    "total_trades": metrics.get("total_trades", 0)
                }
            })
            
        # Sort by sharpe ratio descending
        best_results.sort(key=lambda x: x["metrics"]["sharpe_ratio"], reverse=True)
        
        return {
            "symbol": symbol,
            "timeframe": timeframe,
            "combinations_tested": len(combinations),
            "top_results": best_results[:5]
        }

    # ── Walk-Forward Engine ──────────────────────────────────

    def _run_walk_forward(
        self,
        predictions: list[dict],
        prices: list[dict],
        train_window: int,
        test_window: int,
        stop_loss_pct: float,
        take_profit_pct: float,
        min_confidence: float,
        initial_capital: float,
        slippage_bps: float,
        fee_bps: float,
        timeframe: str,
        intrabar_sequence: str = "auto",
        latency_ms: int = 0,
        position_sizing: str = "full",
        position_fraction: float = 0.1,
    ) -> dict:
        """
        Walk-forward validation: slide a train/test window across time.
        The train window is used only for calibration filtering —
        predictions from the training window are NOT used for trading.
        Only test-window predictions generate trades → NO data leakage.
        """
        total_bars = len(predictions)
        splits = generate_walk_forward_splits(
            total_bars, train_window, test_window
        )

        if not splits:
            logger.warning("    Not enough data for walk-forward, falling back to simple")
            return self._run_simple(
                predictions, prices,
                stop_loss_pct, take_profit_pct, min_confidence, initial_capital,
                slippage_bps, fee_bps, timeframe, intrabar_sequence=intrabar_sequence,
                latency_ms=latency_ms, position_sizing=position_sizing, position_fraction=position_fraction,
            )

        all_trades = []
        fold_results = []

        for split in splits:
            # Only trade on the TEST window (no data leakage)
            test_preds = predictions[split["test_start"]:split["test_end"]]
            test_prices = prices[split["test_start"]:split["test_end"]]

            fold_trades = simulate_trades_event_driven(
                test_preds, test_prices,
                stop_loss_pct, take_profit_pct, min_confidence,
                slippage_bps, fee_bps, intrabar_sequence=intrabar_sequence,
                latency_ms=latency_ms,
                position_sizing=position_sizing,
                position_fraction=position_fraction,
            )

            fold_metrics = compute_trade_metrics(fold_trades)
            fold_metrics["fold"] = split["fold"]
            fold_results.append(fold_metrics)
            all_trades.extend(fold_trades)

        # Aggregate metrics
        trade_metrics = compute_trade_metrics(all_trades)
        equity_points, drawdown_stats = build_equity_curve(all_trades, initial_capital)
        returns = [t["pnl_pct"] for t in all_trades]
        periods_per_year = _periods_per_year(timeframe)
        sharpe = compute_sharpe_ratio(returns, periods_per_year=periods_per_year)
        sortino = compute_sortino_ratio(returns, periods_per_year=periods_per_year)
        annualized_return = compute_annualized_return(
            drawdown_stats.get("equity_return_pct", trade_metrics.get("total_return_pct", 0.0)),
            periods=max(len(prices), 1),
            periods_per_year=periods_per_year,
        )
        confidence_reliability = compute_confidence_reliability(all_trades)

        metrics = {
            **trade_metrics,
            "sharpe_ratio": sharpe,
            "sortino_ratio": sortino,
            "annualized_return_pct": annualized_return,
            **drawdown_stats,
            "confidence_reliability": confidence_reliability,
            "walk_forward_folds": len(splits),
            "per_fold_results": fold_results,
        }
        # Use compounded equity return as the authoritative total_return_pct
        metrics["total_return_pct"] = drawdown_stats.get(
            "equity_return_pct", trade_metrics.get("total_return_pct", 0.0)
        )

        return {
            "metrics": metrics,
            "trades": _serialize_trades(all_trades),
            "equity_curve": equity_points,
        }

    # ── Simple Backtest ──────────────────────────────────────

    def _run_simple(
        self,
        predictions: list[dict],
        prices: list[dict],
        stop_loss_pct: float,
        take_profit_pct: float,
        min_confidence: float,
        initial_capital: float,
        slippage_bps: float,
        fee_bps: float,
        timeframe: str,
        intrabar_sequence: str = "auto",
        latency_ms: int = 0,
        position_sizing: str = "full",
        position_fraction: float = 0.1,
    ) -> dict:
        """Simple full-period backtest (no walk-forward)."""
        trades = simulate_trades_event_driven(
            predictions, prices,
            stop_loss_pct, take_profit_pct, min_confidence,
            slippage_bps, fee_bps, intrabar_sequence=intrabar_sequence,
            latency_ms=latency_ms,
            position_sizing=position_sizing,
            position_fraction=position_fraction,
        )

        trade_metrics = compute_trade_metrics(trades)
        equity_points, drawdown_stats = build_equity_curve(trades, initial_capital)
        returns = [t["pnl_pct"] for t in trades]
        periods_per_year = _periods_per_year(timeframe)
        sharpe = compute_sharpe_ratio(returns, periods_per_year=periods_per_year)
        sortino = compute_sortino_ratio(returns, periods_per_year=periods_per_year)
        annualized_return = compute_annualized_return(
            drawdown_stats.get("equity_return_pct", trade_metrics.get("total_return_pct", 0.0)),
            periods=max(len(prices), 1),
            periods_per_year=periods_per_year,
        )
        confidence_reliability = compute_confidence_reliability(trades)

        metrics = {
            **trade_metrics,
            "sharpe_ratio": sharpe,
            "sortino_ratio": sortino,
            "annualized_return_pct": annualized_return,
            **drawdown_stats,
            "confidence_reliability": confidence_reliability,
            "walk_forward_folds": 0,
            "per_fold_results": [],
        }
        # Use compounded equity return as the authoritative total_return_pct
        metrics["total_return_pct"] = drawdown_stats.get(
            "equity_return_pct", trade_metrics.get("total_return_pct", 0.0)
        )

        return {
            "metrics": metrics,
            "trades": _serialize_trades(trades),
            "equity_curve": equity_points,
        }

    # ── Data Loading ─────────────────────────────────────────

    async def _load_data(
        self,
        symbol: str,
        timeframe: str,
        start_date: datetime | None,
        end_date: datetime | None,
        strict: bool = False,
        strategy_name: str = "ml_prediction",
        parameters: dict | None = None,
        fallback_used: list[str] | None = None,
    ) -> tuple[list[dict], list[dict]]:
        """Load historical predictions and prices, sorted chronologically."""
        params = parameters or {}
        if fallback_used is None:
            fallback_used = []
        # Load price data
        prices = await self.market_repo.get_candles(
            symbol, timeframe, limit=5000
        )

        # ── Auto-fetch from Binance if insufficient data ─────
        if len(prices) < 50:
            if strict:
                logger.info(
                    "   Strict mode: only %d candles in DB for %s/%s — no auto-fetch",
                    len(prices), symbol, timeframe,
                )
            else:
                logger.info(
                    "   Only %d candles in DB for %s/%s — auto-fetching 500 from Binance...",
                    len(prices), symbol, timeframe,
                )
                try:
                    from app.services.data_collector import DataCollectorService
                    collector = DataCollectorService(self.market_repo.db)
                    result = await collector.collect_market_data(
                        symbol=symbol, timeframe=timeframe, limit=1000
                    )
                    logger.info(
                        "   Fetched %d candles from Binance",
                        result.get("candles_upserted", 0),
                    )
                    fallback_used.append("auto_fetch_binance")
                    # Reload prices after fetch
                    prices = await self.market_repo.get_candles(
                        symbol, timeframe, limit=5000
                    )
                except Exception as exc:
                    logger.warning("   Auto-fetch from Binance failed: %s", exc)

        prices = list(reversed(prices))  # oldest first
        prices = sorted(prices, key=lambda p: p.get("timestamp") or datetime.min.replace(tzinfo=timezone.utc))

        # Load/generate predictions
        if strategy_name == "nl_strategy":
            nl_cfg = params.get("nl_strategy") if isinstance(params.get("nl_strategy"), dict) else {}
            preds = self._build_nl_strategy_predictions(prices=prices, symbol=symbol, timeframe=timeframe, strategy_cfg=nl_cfg)
            fallback_used.append("nl_strategy_prediction_builder")
        else:
            preds = await self.predictions_repo.get_predictions(
                symbol, timeframe, limit=5000
            )
            preds = list(reversed(preds))  # oldest first
            preds = sorted(preds, key=lambda p: p.get("timestamp") or datetime.min.replace(tzinfo=timezone.utc))

        # Time-filter if dates are provided
        if start_date:
            preds = [p for p in preds if p.get("timestamp") and p["timestamp"] >= start_date]
            prices = [p for p in prices if p.get("timestamp") and p["timestamp"] >= start_date]
        if end_date:
            preds = [p for p in preds if p.get("timestamp") and p["timestamp"] <= end_date]
            prices = [p for p in prices if p.get("timestamp") and p["timestamp"] <= end_date]

        # Fallback: generate indicator-based predictions if none exist
        if len(preds) < 10 and prices:
            if strict:
                logger.info(
                    "   Strict mode: only %d predictions available, no indicator fallback",
                    len(preds),
                )
            else:
                logger.info(
                    "    Using indicator fallback for backtest (predictions=%d, prices=%d)",
                    len(preds), len(prices),
                )
                fallback_used.append("indicator_prediction_in_load_data")
                preds = self._build_indicator_predictions(prices, symbol, timeframe)

        logger.info(
            "   Loaded %d predictions, %d price bars for %s",
            len(preds), len(prices), symbol,
        )
        return preds, prices

    def _build_nl_strategy_predictions(
        self,
        prices: list[dict],
        symbol: str,
        timeframe: str,
        strategy_cfg: dict,
    ) -> list[dict]:
        """Create synthetic predictions from parsed NL strategy conditions."""
        conditions = strategy_cfg.get("entry_conditions") if isinstance(strategy_cfg, dict) else []
        if not isinstance(conditions, list) or not conditions:
            return []

        entry_logic = str(strategy_cfg.get("entry_logic") or "all").lower()
        if entry_logic not in {"all", "any"}:
            entry_logic = "all"

        predictions: list[dict] = []
        closes: list[float] = []
        volumes: list[float] = []
        ema_state: dict[int, float] = {}
        prev_values: dict[tuple[str, int | None], float] = {}

        for bar in prices:
            close = bar.get("close")
            volume = bar.get("volume", 0)
            ts = bar.get("timestamp")
            if close is None or ts is None:
                continue

            close_f = float(close)
            closes.append(close_f)
            volumes.append(float(volume or 0.0))

            if len(closes) < 35:
                continue

            rsi = compute_rsi(closes)
            macd = compute_macd(closes)
            bollinger = compute_bollinger(closes)
            vol_features = compute_volume_features(volumes) if len(volumes) >= 20 else {}

            condition_hits: list[bool] = []
            bullish_score = 0.0
            bearish_score = 0.0
            reasons: list[str] = []

            for cond in conditions:
                if not isinstance(cond, dict):
                    continue
                indicator = str(cond.get("indicator") or "").lower()
                operator = str(cond.get("operator") or "").lower()
                value = cond.get("value")
                period_raw = cond.get("period")
                period = int(period_raw) if isinstance(period_raw, (int, float)) else None

                current_value: float | None = None
                prev_value: float | None = None

                if indicator == "rsi":
                    current_value = float(rsi) if rsi is not None else None
                elif indicator == "macd_histogram":
                    hist = macd.get("macd_histogram") if isinstance(macd, dict) else None
                    current_value = float(hist) if isinstance(hist, (int, float)) else None
                elif indicator == "macd_line":
                    line = macd.get("macd_line") if isinstance(macd, dict) else None
                    current_value = float(line) if isinstance(line, (int, float)) else None
                elif indicator == "price":
                    current_value = close_f
                elif indicator == "sma":
                    p = max(2, period or 20)
                    if len(closes) >= p:
                        current_value = sum(closes[-p:]) / p
                elif indicator == "ema":
                    p = max(2, period or 20)
                    alpha = 2.0 / (p + 1.0)
                    prev_ema = ema_state.get(p, closes[-2] if len(closes) >= 2 else close_f)
                    ema_now = alpha * close_f + (1.0 - alpha) * prev_ema
                    ema_state[p] = ema_now
                    current_value = ema_now
                elif indicator == "bollinger_percent_b":
                    pb = bollinger.get("bb_percent_b") if isinstance(bollinger, dict) else None
                    current_value = float(pb) if isinstance(pb, (int, float)) else None
                elif indicator == "volume_ratio":
                    vr = vol_features.get("volume_ratio") if isinstance(vol_features, dict) else None
                    current_value = float(vr) if isinstance(vr, (int, float)) else None

                key = (indicator, period)
                prev_value = prev_values.get(key)
                if current_value is not None:
                    prev_values[key] = current_value

                hit = self._evaluate_condition(operator, current_value, prev_value, value)
                condition_hits.append(hit)

                if hit:
                    reasons.append(f"{indicator} {operator} {value}")
                    if operator in {"lt", "lte", "crosses_above"}:
                        bullish_score += 1.0
                    elif operator in {"gt", "gte", "crosses_below"}:
                        bearish_score += 1.0

            if not condition_hits:
                continue

            if entry_logic == "all":
                triggered = all(condition_hits)
            else:
                triggered = any(condition_hits)

            if triggered:
                prediction = "bullish" if bullish_score >= bearish_score else "bearish"
            else:
                prediction = "neutral"

            confidence_base = sum(1 for hit in condition_hits if hit) / max(1, len(condition_hits))
            confidence = round(min(0.95, 0.45 + confidence_base * 0.5), 4)

            predictions.append(
                {
                    "timestamp": ts,
                    "symbol": symbol,
                    "timeframe": timeframe,
                    "prediction": prediction,
                    "confidence": confidence,
                    "model_type": "nl_strategy_backtest",
                    "reasons": reasons,
                    "nl_strategy": {
                        "entry_logic": entry_logic,
                        "matched_conditions": sum(1 for hit in condition_hits if hit),
                        "total_conditions": len(condition_hits),
                    },
                }
            )

        return predictions

    def _evaluate_condition(
        self,
        operator: str,
        current: float | None,
        previous: float | None,
        value: Any,
    ) -> bool:
        if current is None:
            return False

        threshold: float | None = None
        try:
            threshold = float(value) if value is not None else None
        except Exception:
            threshold = None

        if operator == "lt":
            return threshold is not None and current < threshold
        if operator == "lte":
            return threshold is not None and current <= threshold
        if operator == "gt":
            return threshold is not None and current > threshold
        if operator == "gte":
            return threshold is not None and current >= threshold
        if operator == "crosses_above":
            return threshold is not None and previous is not None and previous <= threshold and current > threshold
        if operator == "crosses_below":
            return threshold is not None and previous is not None and previous >= threshold and current < threshold
        return False

    def _build_indicator_predictions(
        self,
        prices: list[dict],
        symbol: str,
        timeframe: str,
    ) -> list[dict]:
        """Create indicator-based predictions aligned to price bars for backtesting."""
        predictions: list[dict] = []
        closes: list[float] = []
        volumes: list[float] = []

        for bar in prices:
            close = bar.get("close")
            volume = bar.get("volume", 0)
            ts = bar.get("timestamp")

            if close is None or ts is None:
                continue

            closes.append(close)
            volumes.append(volume)

            if len(closes) < 40:
                continue

            rsi = compute_rsi(closes)
            macd = compute_macd(closes)
            bollinger = compute_bollinger(closes)
            vol_features = compute_volume_features(volumes) if len(volumes) >= 20 else {}

            scores = {}
            reasons = []

            rsi_score, rsi_reason = IndicatorPredictor._score_rsi(rsi)
            scores["rsi"] = rsi_score
            if rsi_reason:
                reasons.append(rsi_reason)

            macd_score, macd_reason = IndicatorPredictor._score_macd(macd)
            scores["macd"] = macd_score
            if macd_reason:
                reasons.append(macd_reason)

            bb_score, bb_reason = IndicatorPredictor._score_bollinger(bollinger)
            scores["bollinger"] = bb_score
            if bb_reason:
                reasons.append(bb_reason)

            vol_score, vol_reason = IndicatorPredictor._score_volume(vol_features)
            scores["volume"] = vol_score
            if vol_reason:
                reasons.append(vol_reason)

            weighted_sum = sum(
                scores[k] * IndicatorPredictor.WEIGHTS[k] for k in IndicatorPredictor.WEIGHTS
            )

            if weighted_sum > 0.25:
                prediction = "bullish"
            elif weighted_sum < -0.25:
                prediction = "bearish"
            else:
                prediction = "neutral"

            raw_confidence = min(abs(weighted_sum), 1.0)
            confidence = round(0.50 + raw_confidence * 0.45, 4)

            predictions.append({
                "timestamp": ts,
                "symbol": symbol,
                "timeframe": timeframe,
                "prediction": prediction,
                "confidence": confidence,
                "model_type": "indicators_backtest",
                "indicators": {
                    "rsi": rsi,
                    "macd_line": macd.get("macd_line"),
                    "macd_signal": macd.get("macd_signal"),
                    "macd_histogram": macd.get("macd_histogram"),
                    "bb_percent_b": bollinger.get("bb_percent_b"),
                    "bb_width": bollinger.get("bb_width"),
                    "volume_ratio": vol_features.get("volume_ratio"),
                },
                "reasons": reasons,
            })

        return predictions

    async def _mark_failed(self, backtest_id: str, user_id: str, error: str) -> None:
        await self.backtests_repo.update_full(backtest_id, {
            "status": "failed",
            "error_message": error,
            "completed_at": datetime.now(timezone.utc),
        }, user_id=user_id)

    # ── Queries ───────────────────────────────────────────────

    async def list_backtests(self, user_id: str, **kwargs) -> list[dict]:
        return await self.backtests_repo.list_backtests(user_id=user_id, **kwargs)

    async def get_backtest(self, backtest_id: str, user_id: str) -> dict | None:
        return await self.backtests_repo.get_by_id(backtest_id, user_id=user_id)

    async def compare_backtests(self, backtest_ids: list[str], user_id: str) -> list[dict]:
        """Load multiple backtests for side-by-side comparison."""
        results = []
        for bid in backtest_ids:
            bt = await self.backtests_repo.get_by_id(bid, user_id=user_id)
            if bt:
                results.append({
                    "backtest_id": bt["backtest_id"],
                    "strategy_name": bt.get("strategy_name"),
                    "symbol": bt.get("symbol"),
                    "results": bt.get("results", {}),
                    "status": bt.get("status"),
                })
        return results

    async def get_strategy_summary(self, user_id: str) -> list[dict]:
        return await self.backtests_repo.get_strategy_summary(user_id=user_id)

    async def delete_backtest(self, backtest_id: str, user_id: str) -> bool:
        count = await self.backtests_repo.delete_backtest(backtest_id, user_id=user_id)
        return count > 0

    async def delete_all_backtests(self, user_id: str) -> int:
        return await self.backtests_repo.delete_all(user_id=user_id)

    # ── OOS Report ───────────────────────────────────────────

    async def run_oos_report(
        self,
        user_id: str,
        symbol: str = "HBAR/USDT",
        timeframe: str = "1h",
        start_date: datetime | None = None,
        end_date: datetime | None = None,
        oos_ratio: float = 0.3,
        parameters: dict | None = None,
    ) -> dict:
        """
        Run in-sample / out-of-sample split analysis.

        Splits data into IS and OOS portions, runs backtest on each,
        and computes robustness delta.
        """
        params = parameters or {}
        predictions, prices = await self._load_data(
            symbol, timeframe, start_date, end_date,
        )

        if len(prices) < 20 or len(predictions) < 20:
            return {"error": f"Insufficient data: {len(prices)} candles, {len(predictions)} predictions"}

        # Split
        split_idx = int(len(prices) * (1 - oos_ratio))
        is_prices = prices[:split_idx]
        oos_prices = prices[split_idx:]
        is_preds = predictions[:split_idx]
        oos_preds = predictions[split_idx:]

        sl = params.get("stop_loss_pct", 2.0)
        tp = params.get("take_profit_pct", 5.0)
        min_conf = params.get("min_confidence", 0.6)
        fee_bps = params.get("fee_bps", 10.0)
        intrabar_seq = params.get("intrabar_sequence", "auto")

        # Dynamic costs
        vol_factor = self.cost_model.estimate_volatility_factor(prices)
        dynamic_costs = self.cost_model.get_costs(symbol, timeframe, vol_factor, fee_bps)
        slippage = dynamic_costs["slippage_bps"] + dynamic_costs["spread_bps"]

        # Run IS
        is_results = self._run_simple(
            is_preds, is_prices,
            stop_loss_pct=sl, take_profit_pct=tp,
            min_confidence=min_conf,
            initial_capital=params.get("initial_capital", 10000.0),
            slippage_bps=slippage, fee_bps=fee_bps,
            timeframe=timeframe, intrabar_sequence=intrabar_seq,
        )

        # Run OOS
        oos_results = self._run_simple(
            oos_preds, oos_prices,
            stop_loss_pct=sl, take_profit_pct=tp,
            min_confidence=min_conf,
            initial_capital=params.get("initial_capital", 10000.0),
            slippage_bps=slippage, fee_bps=fee_bps,
            timeframe=timeframe, intrabar_sequence=intrabar_seq,
        )

        is_m = is_results["metrics"]
        oos_m = oos_results["metrics"]

        # Compute delta
        delta = {}
        for key in ["total_return_pct", "sharpe_ratio", "sortino_ratio",
                    "win_rate", "profit_factor", "max_drawdown_pct"]:
            is_val = is_m.get(key, 0.0)
            oos_val = oos_m.get(key, 0.0)
            delta[key] = {
                "in_sample": round(is_val, 4),
                "out_of_sample": round(oos_val, 4),
                "delta": round(oos_val - is_val, 4),
                "degradation_pct": round(
                    abs(oos_val - is_val) / max(abs(is_val), 0.0001) * 100, 2
                ) if is_val != 0 else 0.0,
            }

        return {
            "symbol": symbol,
            "timeframe": timeframe,
            "oos_ratio": oos_ratio,
            "is_bars": len(is_prices),
            "oos_bars": len(oos_prices),
            "in_sample_metrics": is_m,
            "out_of_sample_metrics": oos_m,
            "robustness_delta": delta,
            "dynamic_costs": dynamic_costs,
        }

    # ── Cost Stress Test ─────────────────────────────────────

    async def run_cost_stress_test(
        self,
        user_id: str,
        symbol: str = "HBAR/USDT",
        timeframe: str = "1h",
        start_date: datetime | None = None,
        end_date: datetime | None = None,
        fee_multipliers: list[float] | None = None,
        parameters: dict | None = None,
    ) -> dict:
        """
        Run the same backtest with different fee levels (x1, x2, x3)
        to measure PnL, Sharpe, and drawdown sensitivity.
        """
        if fee_multipliers is None:
            fee_multipliers = [1.0, 2.0, 3.0]

        params = parameters or {}
        predictions, prices = await self._load_data(
            symbol, timeframe, start_date, end_date,
        )

        if len(prices) < 10 or len(predictions) < 10:
            return {"error": f"Insufficient data: {len(prices)} candles, {len(predictions)} predictions"}

        base_fee = params.get("fee_bps", 10.0)
        sl = params.get("stop_loss_pct", 2.0)
        tp = params.get("take_profit_pct", 5.0)
        min_conf = params.get("min_confidence", 0.6)
        intrabar_seq = params.get("intrabar_sequence", "auto")

        # Dynamic base slippage
        vol_factor = self.cost_model.estimate_volatility_factor(prices)
        dynamic_costs = self.cost_model.get_costs(symbol, timeframe, vol_factor, base_fee)
        base_slippage = dynamic_costs["slippage_bps"] + dynamic_costs["spread_bps"]

        runs = []
        for mult in fee_multipliers:
            adj_fee = base_fee * mult
            adj_slippage = base_slippage * mult

            result = self._run_simple(
                predictions, prices,
                stop_loss_pct=sl, take_profit_pct=tp,
                min_confidence=min_conf,
                initial_capital=params.get("initial_capital", 10000.0),
                slippage_bps=adj_slippage, fee_bps=adj_fee,
                timeframe=timeframe, intrabar_sequence=intrabar_seq,
            )

            runs.append({
                "fee_multiplier": mult,
                "fee_bps": round(adj_fee, 2),
                "slippage_bps": round(adj_slippage, 2),
                "metrics": {
                    "total_return_pct": result["metrics"].get("total_return_pct", 0.0),
                    "sharpe_ratio": result["metrics"].get("sharpe_ratio", 0.0),
                    "sortino_ratio": result["metrics"].get("sortino_ratio", 0.0),
                    "max_drawdown_pct": result["metrics"].get("max_drawdown_pct", 0.0),
                    "win_rate": result["metrics"].get("win_rate", 0.0),
                    "total_trades": result["metrics"].get("total_trades", 0),
                    "profit_factor": result["metrics"].get("profit_factor", 0.0),
                },
            })

        # Sensitivity summary
        if len(runs) >= 2:
            base_run = runs[0]
            worst_run = runs[-1]
            sensitivity = {
                "return_delta_pct": round(
                    worst_run["metrics"]["total_return_pct"] - base_run["metrics"]["total_return_pct"], 4
                ),
                "sharpe_delta": round(
                    worst_run["metrics"]["sharpe_ratio"] - base_run["metrics"]["sharpe_ratio"], 4
                ),
                "drawdown_delta_pct": round(
                    worst_run["metrics"]["max_drawdown_pct"] - base_run["metrics"]["max_drawdown_pct"], 4
                ),
            }
        else:
            sensitivity = {}

        return {
            "symbol": symbol,
            "timeframe": timeframe,
            "base_costs": dynamic_costs,
            "fee_multipliers": fee_multipliers,
            "runs": runs,
            "sensitivity": sensitivity,
        }

    # ── Reliability Score ────────────────────────────────────

    async def compute_reliability(
        self,
        user_id: str,
        symbol: str = "HBAR/USDT",
        timeframe: str = "1h",
        start_date: datetime | None = None,
        end_date: datetime | None = None,
        parameters: dict | None = None,
    ) -> dict:
        """
        Compute composite reliability score (0-100) for a backtest config.

        Runs: base backtest, OOS report, and cost stress test,
        then feeds results into the reliability scorer.
        """
        params = parameters or {}

        # 1. Base backtest
        base_result = await self.run_backtest(
            user_id=user_id,
            symbol=symbol,
            timeframe=timeframe,
            start_date=start_date,
            end_date=end_date,
            parameters=params,
            walk_forward=True,
        )
        base_metrics = base_result.get("results", {})

        # 2. OOS report
        oos_report = await self.run_oos_report(
            user_id=user_id,
            symbol=symbol,
            timeframe=timeframe,
            start_date=start_date,
            end_date=end_date,
            parameters=params,
        )
        oos_metrics = oos_report.get("out_of_sample_metrics")

        # 3. Cost stress test
        cost_stress = await self.run_cost_stress_test(
            user_id=user_id,
            symbol=symbol,
            timeframe=timeframe,
            start_date=start_date,
            end_date=end_date,
            parameters=params,
        )

        # 4. Compute score
        score = compute_reliability_score(
            metrics=base_metrics,
            cost_sensitivity=cost_stress,
            oos_metrics=oos_metrics,
        )

        return {
            "symbol": symbol,
            "timeframe": timeframe,
            "reliability": score,
            "base_metrics": base_metrics,
            "oos_report": oos_report,
            "cost_stress": cost_stress,
        }

    # ── Dynamic Costs Query ──────────────────────────────────

    def get_dynamic_costs(
        self,
        symbol: str,
        timeframe: str = "1h",
        prices: list[dict] | None = None,
    ) -> dict:
        """Get dynamic cost estimate for a symbol/timeframe."""
        vol_factor = 1.0
        if prices:
            vol_factor = self.cost_model.estimate_volatility_factor(prices)
        return self.cost_model.get_costs(symbol, timeframe, vol_factor)


def _serialize_trades(trades: list[dict]) -> list[dict]:
    """Ensure trades are JSON-serializable."""
    serialized = []
    for t in trades:
        st = dict(t)
        for k in ("entry_time", "exit_time"):
            if k in st and st[k] is not None and hasattr(st[k], "isoformat"):
                st[k] = st[k].isoformat()
        serialized.append(st)
    return serialized


def _periods_per_year(timeframe: str) -> float:
    mapping = {
        "1m": 365 * 24 * 60,
        "5m": 365 * 24 * 12,
        "15m": 365 * 24 * 4,
        "30m": 365 * 24 * 2,
        "1h": 365 * 24,
        "4h": 365 * 6,
        "1d": 365,
        "1w": 52,
    }
    return mapping.get(timeframe, 365 * 24)
