"""
Backtesting router.
"""
from typing import Optional
import structlog
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.dependencies import (
    enforce_user_scope,
    get_authenticated_user_id,
    get_database,
    limiter,
)
from app.models.backtests import BacktestCompareRequest, BacktestRunRequest, BacktestOptimizeRequest, BacktestParameters
from app.services.backtesting import BacktestingService
from app.services.nl_strategy_parser import NLStrategyParserService
from app.services.analytics_p0_reference import build_p0_reference_dataset
from app.services.analytics_intelligence import AnalyticsIntelligenceService
from app.services.backtest_monte_carlo import run_monte_carlo
import dataclasses

router = APIRouter(prefix="/api/v1/backtest", tags=["Backtesting"])
logger = structlog.get_logger(__name__)


# ── Request Models ───────────────────────────────────────────

class OOSReportRequest(BaseModel):
    symbol: str = Field(default="HBAR/USDT")
    timeframe: str = Field(default="1h")
    oos_ratio: float = Field(default=0.3, ge=0.1, le=0.5)
    parameters: BacktestParameters = Field(default_factory=BacktestParameters)


class CostStressRequest(BaseModel):
    symbol: str = Field(default="HBAR/USDT")
    timeframe: str = Field(default="1h")
    fee_multipliers: list[float] = Field(default=[1.0, 2.0, 3.0])
    parameters: BacktestParameters = Field(default_factory=BacktestParameters)


class ReliabilityRequest(BaseModel):
    symbol: str = Field(default="HBAR/USDT")
    timeframe: str = Field(default="1h")
    parameters: BacktestParameters = Field(default_factory=BacktestParameters)


class MonteCarloRequest(BaseModel):
    backtest_id: str = Field(..., description="ID of an existing completed backtest")
    n_simulations: int = Field(default=1000, ge=100, le=5000)
    initial_capital: float = Field(default=10000.0, ge=1.0)


class NLStrategyParseRequest(BaseModel):
    text: str = Field(..., min_length=5, description="Natural language strategy rules")
    symbol: str = Field(default="HBAR/USDT")
    timeframe: str = Field(default="1h")
    prefer_llm: bool = Field(default=True)


class NLStrategyParseAndRunRequest(NLStrategyParseRequest):
    walk_forward: bool = Field(default=True)
    start_date: datetime | None = Field(default=None)
    end_date: datetime | None = Field(default=None)


# ── Service Factory ──────────────────────────────────────────

def _service(db=Depends(get_database)) -> BacktestingService:
    if db is None:
        raise HTTPException(status_code=503, detail="MongoDB is not connected")
    return BacktestingService(db)


def _nl_parser() -> NLStrategyParserService:
    return NLStrategyParserService()


@router.post("/nl/parse")
@limiter.limit("20/minute")
async def parse_nl_strategy(
    request: Request,
    body: NLStrategyParseRequest,
    parser: NLStrategyParserService = Depends(_nl_parser),
):
    """Translate natural language trading rules into structured strategy JSON."""
    try:
        return await parser.parse(
            text=body.text,
            symbol=body.symbol,
            timeframe=body.timeframe,
            prefer_llm=body.prefer_llm,
        )
    except (Exception, ValueError, TypeError, KeyError) as exc:
        logger.error("nl_strategy_parse_failed", exc_info=True)
        raise HTTPException(status_code=502, detail="NL strategy parser unavailable") from exc


@router.post("/nl/parse-and-run")
@limiter.limit("10/minute")
async def parse_and_run_nl_strategy(
    request: Request,
    body: NLStrategyParseAndRunRequest,
    svc: BacktestingService = Depends(_service),
    parser: NLStrategyParserService = Depends(_nl_parser),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Parse NL strategy text and immediately execute a backtest using parsed rules."""
    try:
        parsed = await parser.parse(
            text=body.text,
            symbol=body.symbol,
            timeframe=body.timeframe,
            prefer_llm=body.prefer_llm,
        )

        payload = parsed.get("backtest_payload") or {}
        parameters = payload.get("parameters") if isinstance(payload.get("parameters"), dict) else {}

        backtest = await svc.run_backtest(
            user_id=auth_user_id,
            strategy_name="nl_strategy",
            symbol=str(payload.get("symbol") or body.symbol),
            timeframe=str(payload.get("timeframe") or body.timeframe),
            start_date=body.start_date,
            end_date=body.end_date,
            parameters=parameters,
            walk_forward=body.walk_forward,
        )

        return {
            "status": "ok",
            "parsed": parsed,
            "backtest": backtest,
        }
    except HTTPException:
        raise
    except (Exception, ValueError, TypeError, KeyError) as exc:
        logger.error("nl_strategy_parse_and_run_failed", exc_info=True)
        raise HTTPException(status_code=502, detail="NL strategy parse-and-run failed") from exc


@router.post("/run")
@limiter.limit("5/minute")
async def run_backtest(
    request: Request,
    body: BacktestRunRequest,
    svc: BacktestingService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Launch a new backtest simulation with walk-forward validation."""
    enforce_user_scope(body.user_id, auth_user_id)
    try:
        return await svc.run_backtest(
            user_id=auth_user_id,
            strategy_name=body.strategy_name,
            symbol=body.symbol,
            timeframe=body.timeframe,
            start_date=body.start_date,
            end_date=body.end_date,
            parameters=body.parameters.model_dump() if body.parameters else None,
            walk_forward=body.walk_forward,
        )
    except HTTPException:
        raise
    except (Exception, ValueError, TypeError, KeyError) as exc:
        logger.error(
            "backtest_run_failed",
            exc_info=True,
            extra={"user_id": auth_user_id, "symbol": body.symbol, "timeframe": body.timeframe},
        )
        raise HTTPException(status_code=502, detail="Backtest engine unavailable") from exc


@router.get("/results")
async def list_backtests(
    user_id: Optional[str] = Query(default=None),
    strategy_name: str | None = Query(default=None),
    symbol: str | None = Query(default=None),
    status: str | None = Query(default=None),
    limit: int = Query(default=20, le=100),
    svc: BacktestingService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """List backtest results for the authenticated user."""
    enforce_user_scope(user_id, auth_user_id)
    try:
        return await svc.list_backtests(
            user_id=auth_user_id,
            strategy_name=strategy_name,
            symbol=symbol,
            status=status,
            limit=limit,
        )
    except HTTPException:
        raise
    except (Exception, ValueError, TypeError, KeyError) as exc:
        logger.error(
            "backtest_list_failed",
            exc_info=True,
            extra={"user_id": auth_user_id, "symbol": symbol, "status": status, "limit": limit},
        )
        raise HTTPException(status_code=502, detail="Backtest results unavailable") from exc


@router.get("/results/{backtest_id}")
async def get_backtest(
    backtest_id: str,
    user_id: Optional[str] = Query(default=None),
    svc: BacktestingService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Get a single backtest by ID."""
    enforce_user_scope(user_id, auth_user_id)
    result = await svc.get_backtest(backtest_id, user_id=auth_user_id)
    if not result:
        raise HTTPException(status_code=404, detail=f"Backtest '{backtest_id}' not found")
    return result


@router.post("/compare")
async def compare_backtests(
    body: BacktestCompareRequest,
    user_id: Optional[str] = Query(default=None),
    svc: BacktestingService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Compare multiple backtest results side-by-side."""
    enforce_user_scope(user_id, auth_user_id)
    try:
        return await svc.compare_backtests(body.backtest_ids, user_id=auth_user_id)
    except HTTPException:
        raise
    except (Exception, ValueError, TypeError, KeyError) as exc:
        logger.error(
            "backtest_compare_failed",
            exc_info=True,
            extra={"user_id": auth_user_id, "backtest_count": len(body.backtest_ids)},
        )
        raise HTTPException(status_code=502, detail="Backtest comparison unavailable") from exc


@router.get("/strategies/summary")
async def strategy_summary(
    user_id: Optional[str] = Query(default=None),
    svc: BacktestingService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Get aggregate performance summary across strategies for current user."""
    enforce_user_scope(user_id, auth_user_id)
    return await svc.get_strategy_summary(user_id=auth_user_id)


@router.delete("/results/{backtest_id}")
async def delete_backtest(
    backtest_id: str,
    user_id: Optional[str] = Query(default=None),
    svc: BacktestingService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Delete a specific backtest."""
    enforce_user_scope(user_id, auth_user_id)
    deleted = await svc.delete_backtest(backtest_id, user_id=auth_user_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Backtest not found")
    return {"status": "deleted", "backtest_id": backtest_id}


@router.delete("/results")
async def delete_all_backtests(
    user_id: Optional[str] = Query(default=None),
    svc: BacktestingService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Delete all backtests for the authenticated user only."""
    enforce_user_scope(user_id, auth_user_id)
    count = await svc.delete_all_backtests(user_id=auth_user_id)
    return {"status": "deleted", "count": count}


# ── P1/P2 Endpoints ─────────────────────────────────────────


@router.post("/oos-report")
@limiter.limit("3/minute")
async def oos_report(
    request: Request,
    body: OOSReportRequest,
    svc: BacktestingService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Run In-Sample / Out-of-Sample split analysis with robustness delta."""
    try:
        return await svc.run_oos_report(
            user_id=auth_user_id,
            symbol=body.symbol,
            timeframe=body.timeframe,
            oos_ratio=body.oos_ratio,
            parameters=body.parameters.model_dump() if body.parameters else None,
        )
    except (Exception, ValueError, TypeError, KeyError) as exc:
        logger.error("oos_report_failed", exc_info=True)
        raise HTTPException(status_code=502, detail="OOS report failed") from exc


@router.post("/cost-stress")
@limiter.limit("3/minute")
async def cost_stress_test(
    request: Request,
    body: CostStressRequest,
    svc: BacktestingService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Run cost stress test with multiple fee multipliers (x1, x2, x3)."""
    try:
        return await svc.run_cost_stress_test(
            user_id=auth_user_id,
            symbol=body.symbol,
            timeframe=body.timeframe,
            fee_multipliers=body.fee_multipliers,
            parameters=body.parameters.model_dump() if body.parameters else None,
        )
    except (Exception, ValueError, TypeError, KeyError) as exc:
        logger.error("cost_stress_failed", exc_info=True)
        raise HTTPException(status_code=502, detail="Cost stress test failed") from exc


@router.post("/reliability")
@limiter.limit("2/minute")
async def reliability_score(
    request: Request,
    body: ReliabilityRequest,
    svc: BacktestingService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Compute composite reliability score (0-100) with grade A-F."""
    try:
        return await svc.compute_reliability(
            user_id=auth_user_id,
            symbol=body.symbol,
            timeframe=body.timeframe,
            parameters=body.parameters.model_dump() if body.parameters else None,
        )
    except (Exception, ValueError, TypeError, KeyError) as exc:
        logger.error("reliability_score_failed", exc_info=True)
        raise HTTPException(status_code=502, detail="Reliability score computation failed") from exc


@router.get("/costs/{symbol}")
async def get_costs(
    symbol: str,
    timeframe: str = Query(default="1h"),
    svc: BacktestingService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Get dynamic cost estimate (spread, slippage, fees) for a symbol/timeframe."""
    return svc.get_dynamic_costs(symbol=symbol.replace("-", "/"), timeframe=timeframe)


@router.get("/analytics/p0-reference")
async def get_analytics_p0_reference(
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Return fixed dataset used to validate KPI and performance curve consistency in UI."""
    _ = auth_user_id
    return build_p0_reference_dataset()


@router.get("/analytics/regimes")
async def get_regime_comparison(
    symbol: str | None = Query(default=None),
    timeframe: str | None = Query(default=None),
    limit: int = Query(default=300, ge=1, le=2000),
    db=Depends(get_database),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Comparative strategy performance segmented by market regime."""
    if db is None:
        raise HTTPException(status_code=503, detail="MongoDB is not connected")
    svc = AnalyticsIntelligenceService(db)
    return await svc.get_regime_comparison(
        user_id=auth_user_id,
        symbol=symbol,
        timeframe=timeframe,
        limit=limit,
    )


@router.get("/analytics/heatmaps")
async def get_performance_heatmaps(
    symbol: str | None = Query(default=None),
    timeframe: str | None = Query(default=None),
    limit: int = Query(default=300, ge=1, le=2000),
    db=Depends(get_database),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Performance heatmaps across hour/day/timeframe/asset dimensions."""
    if db is None:
        raise HTTPException(status_code=503, detail="MongoDB is not connected")
    svc = AnalyticsIntelligenceService(db)
    return await svc.get_performance_heatmaps(
        user_id=auth_user_id,
        symbol=symbol,
        timeframe=timeframe,
        limit=limit,
    )


@router.post("/analytics/weekly-report/generate")
async def generate_weekly_report(
    lookback_days: int = Query(default=7, ge=1, le=30),
    db=Depends(get_database),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Generate and persist a weekly analytics report on-demand."""
    if db is None:
        raise HTTPException(status_code=503, detail="MongoDB is not connected")
    svc = AnalyticsIntelligenceService(db)
    return await svc.generate_and_store_weekly_report(
        user_id=auth_user_id,
        lookback_days=lookback_days,
        trigger="manual",
    )


@router.post("/monte-carlo")
@limiter.limit("3/minute")
async def monte_carlo_simulation(
    request: Request,
    body: MonteCarloRequest,
    svc: BacktestingService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Run Monte Carlo permutation test on an existing backtest's trade list."""
    bt = await svc.get_backtest(body.backtest_id, user_id=auth_user_id)
    if not bt:
        raise HTTPException(status_code=404, detail="Backtest not found")

    trades = bt.get("trades") or []
    if not trades:
        raise HTTPException(
            status_code=422,
            detail="Backtest contains no trades — cannot run Monte Carlo simulation.",
        )

    try:
        result = run_monte_carlo(
            trades=trades,
            n_simulations=body.n_simulations,
            initial_capital=body.initial_capital,
        )
        return {
            "status": "ok",
            "backtest_id": body.backtest_id,
            "n_simulations": result.n_simulations,
            "initial_capital": result.initial_capital,
            "summary": {
                "median_return_pct": result.median_return_pct,
                "median_max_drawdown_pct": result.median_max_drawdown_pct,
                "worst_case_return_pct": result.worst_case_return_pct,
                "best_case_return_pct": result.best_case_return_pct,
                "worst_case_max_drawdown_pct": result.worst_case_max_drawdown_pct,
                "prob_profit": result.prob_profit,
                "prob_ruin": result.prob_ruin,
            },
            "percentile_curves": result.percentile_curves,
        }
    except (Exception, ValueError, TypeError, KeyError) as exc:
        logger.error("monte_carlo_failed", exc_info=True, extra={"backtest_id": body.backtest_id})
        raise HTTPException(status_code=502, detail="Monte Carlo simulation failed") from exc


@router.get("/analytics/weekly-reports")
async def list_weekly_reports(
    limit: int = Query(default=20, ge=1, le=200),
    db=Depends(get_database),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """List persisted weekly analytics reports history for the authenticated user."""
    if db is None:
        raise HTTPException(status_code=503, detail="MongoDB is not connected")
    svc = AnalyticsIntelligenceService(db)
    return await svc.list_weekly_reports(user_id=auth_user_id, limit=limit)

