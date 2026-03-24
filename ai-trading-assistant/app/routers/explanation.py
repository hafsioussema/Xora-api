"""
Explanation Layer Router
"""
from fastapi import APIRouter, Depends, Query, HTTPException
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.dependencies import get_authenticated_user_id, get_database
from app.services.explanation import ExplanationService
from app.models.explanations import ExplainRequest

router = APIRouter(
    prefix="/api/v1/explain",
    tags=["Explanation"],
    dependencies=[Depends(get_authenticated_user_id)],
)


def _service(db: AsyncIOMotorDatabase = Depends(get_database)) -> ExplanationService:
    if db is None:
        raise HTTPException(status_code=503, detail="MongoDB is not connected")
    return ExplanationService(db)


# ── Generate Explanation ─────────────────────────────────────

@router.post("/generate")
async def generate_explanation(
    body: ExplainRequest,
    svc: ExplanationService = Depends(_service),
):
    """Generate SHAP-based explanation for the latest prediction."""
    return await svc.explain_prediction(
        symbol=body.symbol,
        timeframe=body.timeframe,
        use_shap=body.use_shap,
        use_llm=body.use_llm,
        top_k=body.top_k,
    )


# ── Query Explanations ──────────────────────────────────────

@router.get("/latest/{symbol:path}")
async def get_latest_explanation(
    symbol: str,
    timeframe: str = Query(default="1h"),
    svc: ExplanationService = Depends(_service),
):
    """Get the latest stored explanation."""
    result = await svc.get_explanation(symbol, timeframe)
    return result or {"symbol": symbol, "message": "No explanations found"}


@router.get("/prediction/{prediction_id}")
async def get_explanation_by_prediction(
    prediction_id: str,
    svc: ExplanationService = Depends(_service),
):
    """Get explanation linked to a specific prediction."""
    result = await svc.get_explanation_by_prediction(prediction_id)
    if not result:
        raise HTTPException(status_code=404, detail="Explanation not found")
    return result


@router.get("/history/{symbol:path}")
async def get_explanation_history(
    symbol: str,
    timeframe: str = Query(default="1h"),
    limit: int = Query(default=20, le=100),
    svc: ExplanationService = Depends(_service),
):
    """Get historical explanations for a symbol."""
    return await svc.get_explanation_history(symbol, timeframe, limit)


@router.get("/features/{symbol:path}/frequency")
async def get_feature_frequency(
    symbol: str,
    limit: int = Query(default=10, le=30),
    svc: ExplanationService = Depends(_service),
):
    """Get most frequently important features across explanations."""
    return await svc.get_feature_frequency(symbol, limit)
