"""
Model Health & Credibility Scoring Service.
Tracks rolling degradation metrics, triggers alerts, and evaluates model trustworthiness.
"""
import math
import structlog
from datetime import datetime, timezone

from motor.motor_asyncio import AsyncIOMotorDatabase
from app.repositories.predictions_repo import PredictionsRepository

logger = structlog.get_logger(__name__)

class ModelHealthMonitor:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.predictions_repo = PredictionsRepository(db)

    async def evaluate_live_health(self, limit: int = 100) -> dict:
        """
        Computes rolling accuracy, Sharpe, and calibration metrics for 
        recent evaluated predictions. Generates alerts if degradation detected.
        """
        # Fetch the most recent evaluated predictions
        query = {"evaluated": True}
        # Aggregate by symbol/model_type or just pull globally? Let's do per symbol
        symbols = await self.db["predictions"].distinct("symbol", query)
        
        results = {}
        alerts_generated = 0
        
        for symbol in symbols:
            recent_preds = await self.predictions_repo.find_many(
                {"symbol": symbol, "evaluated": True},
                sort=[("evaluated_at", -1)],
                limit=limit
            )
            
            if len(recent_preds) < 10:
                continue
                
            correct = sum(1 for p in recent_preds if p.get("is_correct"))
            total = len(recent_preds)
            win_rate = correct / total
            
            returns = [p.get("actual_return_pct", 0) for p in recent_preds]
            mean_ret = sum(returns) / total
            variance = sum((r - mean_ret) ** 2 for r in returns) / (total - 1) if total > 1 else 0
            std_ret = math.sqrt(variance)
            
            # Simplified rough Sharpe ratio for recent window (hourly approx)
            rolling_sharpe = 0.0
            if std_ret > 0:
                rolling_sharpe = (mean_ret / std_ret) * math.sqrt(24 * 365) # Assuming 1h timeframe
                
            sum_conf = sum(p.get("confidence", 0) for p in recent_preds)
            avg_conf = sum_conf / total
            calibration_gap = win_rate - avg_conf
            
            health_status = "healthy"
            reasons = []
            
            if win_rate < 0.40:
                health_status = "degraded"
                reasons.append(f"Win rate fell to {win_rate:.1%}")
                
            if rolling_sharpe < 0:
                health_status = "degraded"
                reasons.append(f"Rolling Sharpe became negative ({rolling_sharpe:.2f})")
                
            if calibration_gap < -0.15:
                # Model is overconfident by 15%+
                health_status = "degraded"
                reasons.append(f"Model overconfident: WinRate {win_rate:.1%} vs Conf {avg_conf:.1%}")
                
            results[symbol] = {
                "rolling_accuracy": round(win_rate, 4),
                "rolling_sharpe": round(rolling_sharpe, 4),
                "calibration_gap": round(calibration_gap, 4),
                "avg_confidence": round(avg_conf, 4),
                "total_samples": total,
                "status": health_status,
                "reasons": reasons
            }
            
            # Generate dashboard alert
            if health_status == "degraded":
                await self._trigger_degradation_alert(symbol, reasons, results[symbol])
                alerts_generated += 1
                
        return {"status": "completed", "evaluated_symbols": list(results.keys()), "health": results, "alerts_emitted": alerts_generated}

    async def _trigger_degradation_alert(self, symbol: str, reasons: list[str], metrics: dict):
        """Routes alerts directly into decision_alerts for dashboard visibility."""
        alert_doc = {
            "timestamp": datetime.now(timezone.utc),
            "symbol": symbol,
            "type": "model_degradation",
            "title": f"Model Health Warning: {symbol}",
            "message": " | ".join(reasons),
            "metrics_snapshot": metrics,
            "severity": "high",
            "is_read": False,
        }
        await self.db["decision_alerts"].insert_one(alert_doc)
        logger.warning(f"Model Health Alert emitted for {symbol}", reasons=reasons)

    @staticmethod
    def compute_credibility_score(metrics: dict, backtest_obj: dict = None) -> dict:
        """
        Phase 3: Compute Model Trustworthiness (0-100 scale)
        """
        score = 0
        details = {}
        
        # 1. OOS Baseline Outperformance (20 pts)
        win_rate = metrics.get("win_rate", 0)
        base_majority = metrics.get("baseline_accuracy_majority", 0.33)
        if win_rate > base_majority + 0.05:
            score += 20
            details["baseline"] = 20
        elif win_rate > base_majority:
            score += 10
            details["baseline"] = 10
        else:
            details["baseline"] = 0
            
        # 2. Stability (CV vs final) (20 pts)
        # Check standard deviation across walk-forward folds if available
        folds = metrics.get("per_fold_results", [])
        if folds and len(folds) > 1:
            fold_win_rates = [f.get("win_rate", 0) for f in folds]
            mean_fw = sum(fold_win_rates) / len(fold_win_rates)
            variance_fw = sum((f - mean_fw) ** 2 for f in fold_win_rates) / len(fold_win_rates)
            std_fw = math.sqrt(variance_fw)
            if std_fw < 0.05:
                score += 20
                details["stability"] = 20
            elif std_fw < 0.10:
                score += 10
                details["stability"] = 10
            else:
                details["stability"] = 0
        else:
            # Default fallback if walk-forward fold data missing
            score += 10
            details["stability"] = 10
            
        # 3. Drawdown Control (15 pts) -> Scales linearly down to 0 points if Max DD exceeds 25%.
        max_dd = metrics.get("max_drawdown_pct", 0)
        if max_dd <= 5:
            pts = 15
        elif max_dd >= 25:
            pts = 0
        else:
            # linear between 5 and 25
            pts = 15 * (1 - ((max_dd - 5) / 20))
        pts = round(pts)
        score += pts
        details["drawdown_control"] = pts
        
        # 4. Regime Robustness (15 pts) -> Penalized if win rate in Range vs Trend varies by > 30%
        regime_stats = metrics.get("regime_analysis", {})
        if regime_stats:
            trend_wr = regime_stats.get("trend", {}).get("win_rate", 0)
            range_wr = regime_stats.get("range", {}).get("win_rate", 0)
            delta = abs(trend_wr - range_wr)
            if delta < 0.10:
                score += 15
                details["regime_robustness"] = 15
            elif delta <= 0.30:
                pts = int(15 * (1 - ((delta - 0.10)/0.20)))
                score += pts
                details["regime_robustness"] = pts
            else:
                details["regime_robustness"] = 0
        else:
            score += 7
            details["regime_robustness"] = 7
            
        # 5. Live Calibration (15 pts) -> Penalized if confidence overestimates actual probability
        calibration_data = metrics.get("confidence_reliability", [])
        if calibration_data:
            # Compute average calibration gap
            gaps = [abs(b.get("calibration_gap", 0)) for b in calibration_data]
            avg_gap = sum(gaps) / len(gaps) if gaps else 0
            if avg_gap < 0.05:
                score += 15
                details["live_calibration"] = 15
            elif avg_gap < 0.15:
                pts = int(15 * (1 - ((avg_gap - 0.05)/0.10)))
                score += pts
                details["live_calibration"] = pts
            else:
                details["live_calibration"] = 0
        else:
            score += 7
            details["live_calibration"] = 7
            
        # 6. Return Consistency (5 pts) -> Penalize highly volatile equity curves using Sortino
        sortino = metrics.get("sortino_ratio", 0)
        if sortino > 2.0:
            score += 5
            details["return_consistency"] = 5
        elif sortino > 1.0:
            score += 3
            details["return_consistency"] = 3
        else:
            details["return_consistency"] = 0
            
        # 7. Cost Sensitivity (10 pts) -> Avg PnL must be >> dynamic costs (slippage + spread)
        costs = metrics.get("dynamic_costs", {})
        avg_win = metrics.get("avg_win_pct", 0)
        avg_loss = metrics.get("avg_loss_pct", 0)
        avg_trade = (avg_win * win_rate) - (avg_loss * (1 - win_rate))
        
        dyn_slippage = costs.get("slippage_bps", 0) + costs.get("spread_bps", 0)
        # convert bps to pct:
        cost_pct = dyn_slippage / 100.0
        
        if avg_trade > cost_pct * 3:
            score += 10
            details["cost_sensitivity"] = 10
        elif avg_trade > cost_pct:
            score += 5
            details["cost_sensitivity"] = 5
        else:
            details["cost_sensitivity"] = 0
            
        # Determine status with Hybrid Economic Veto
        profit_factor = metrics.get("profit_factor", 1.0)
        status = "reliable"
        
        # 1. Negative EV Veto
        if avg_trade < 0:
            status = "risky"
            score = min(score, 59)
            details["veto"] = "EV < 0"
        
        # 2. Profit Factor Penalty
        elif profit_factor < 1.0:
            score -= 20
            if score >= 60:
                status = "usable"
            else:
                status = "risky"
            details["penalty"] = "PF < 1.0 (-20 pts)"
        
        # Standard grading if no vetos
        else:
            if score >= 80:
                status = "reliable"
            elif score >= 60:
                status = "usable"
            else:
                status = "risky"
            
        return {
            "credibility_score": score,
            "status": status,
            "components": details
        }
