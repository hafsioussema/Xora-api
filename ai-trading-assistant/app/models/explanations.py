"""
Explanation document schemas.
"""
from datetime import datetime
from typing import Literal
from pydantic import BaseModel, Field


class FeatureImportance(BaseModel):
    """Single feature's importance in a prediction."""

    feature_name: str
    importance: float = Field(description="SHAP value magnitude")
    direction: Literal["positive", "negative", "neutral"] = "neutral"
    value: float | None = Field(
        default=None, description="The actual feature value used"
    )
    interpretation: str = Field(
        default="", description="Human-readable interpretation"
    )


class ExplanationDocument(BaseModel):
    """Explanation linked to a specific prediction, stored in MongoDB."""

    prediction_id: str = Field(
        ..., description="Reference to the prediction this explains"
    )
    symbol: str = Field(..., examples=["HBAR/USDT"])
    timeframe: str = Field(default="1h")
    timestamp: datetime

    # Prediction context
    prediction: str = Field(description="bullish/bearish/neutral")
    confidence: float = Field(ge=0, le=1)
    model_type: str = Field(default="ensemble")

    # SHAP-based importance
    feature_importances: list[FeatureImportance] = Field(
        default_factory=list,
        description="Top features ranked by importance",
    )
    top_bullish_factors: list[str] = Field(default_factory=list)
    top_bearish_factors: list[str] = Field(default_factory=list)

    # Rule-based factor analysis
    factors: list[dict] = Field(
        default_factory=list,
        description="Key indicator interpretations",
    )

    # Narrative
    narrative: str = Field(
        default="", description="Human-readable summary"
    )
    llm_summary: str | None = Field(
        default=None, description="Optional LLM-generated summary"
    )

    created_at: datetime = Field(default_factory=datetime.utcnow)


class ExplainRequest(BaseModel):
    """Request body for generating an explanation."""

    symbol: str = Field(default="HBAR/USDT")
    timeframe: str = Field(default="1h")
    use_shap: bool = Field(default=True, description="Compute SHAP values")
    use_llm: bool = Field(default=False, description="Generate LLM summary")
    top_k: int = Field(
        default=10, ge=3, le=30,
        description="Number of top features to include",
    )
