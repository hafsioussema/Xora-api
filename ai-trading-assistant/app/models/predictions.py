"""
Prediction and Model Version document schemas.
"""
from datetime import datetime
from typing import Literal
from pydantic import BaseModel, Field


# ── Prediction labels ────────────────────────────────────────
PredictionLabel = Literal["bullish", "bearish", "neutral"]


class PredictionDocument(BaseModel):
    """A single ML prediction stored in MongoDB."""

    timestamp: datetime
    symbol: str = Field(..., examples=["HBAR/USDT"])
    timeframe: str = Field(..., examples=["1h", "4h"])
    prediction: PredictionLabel
    confidence: float = Field(..., ge=0.0, le=1.0)
    probabilities: dict[str, float] = Field(
        default_factory=dict,
        description="Per-class probabilities",
        examples=[{"bullish": 0.65, "neutral": 0.25, "bearish": 0.10}],
    )
    model_version: str = Field(..., description="Reference to model_versions.version_id")
    model_type: str = Field(
        default="ensemble",
        examples=["xgboost", "lightgbm", "lstm", "ensemble"],
    )
    features_snapshot: dict[str, float | None] = Field(
        default_factory=dict,
        description="Features used for this prediction (for explainability)",
    )
    created_at: datetime = Field(default_factory=datetime.utcnow)


class PredictionQuery(BaseModel):
    """Query parameters for prediction lookups."""

    symbol: str
    timeframe: str = "1h"
    model_type: str | None = None
    limit: int = Field(default=50, le=500)


# ── Model Version ────────────────────────────────────────────

class ModelVersionDocument(BaseModel):
    """Metadata for a trained model version."""

    version_id: str = Field(..., description="Unique version identifier, e.g. xgboost_v3")
    model_type: str = Field(..., examples=["xgboost", "lightgbm", "lstm", "ensemble"])
    symbol: str = Field(..., examples=["HBAR/USDT"])
    timeframe: str = Field(..., examples=["1h"])

    # Training info
    accuracy: float = Field(default=0.0, ge=0.0, le=1.0)
    f1_score: float = Field(default=0.0, ge=0.0, le=1.0)
    precision: float = Field(default=0.0, ge=0.0, le=1.0)
    recall: float = Field(default=0.0, ge=0.0, le=1.0)
    rmse: float | None = Field(default=None, ge=0.0)
    mae: float | None = Field(default=None, ge=0.0)
    r2_score: float | None = Field(default=None)
    label_mode: Literal["ternary", "binary", "regression"] = Field(default="ternary")
    prediction_target: dict = Field(default_factory=dict)

    training_samples: int = Field(default=0)
    test_samples: int = Field(default=0)
    feature_names: list[str] = Field(default_factory=list)
    hyperparameters: dict = Field(default_factory=dict)

    # File path
    model_path: str = Field(..., description="Filesystem path to .joblib model file")

    # Status
    is_active: bool = Field(default=True, description="Whether this version is the current one")
    created_at: datetime = Field(default_factory=datetime.utcnow)


class TrainRequest(BaseModel):
    """Request body for training a new model."""

    symbol: str = Field(default="HBAR/USDT")
    timeframe: str = Field(default="1h")
    model_types: list[str] = Field(
        default=["xgboost", "lightgbm"],
        examples=[["xgboost", "lightgbm", "lstm"]],
    )
    test_size: float = Field(default=0.2, ge=0.1, le=0.5)
    lookback: int = Field(default=500, ge=50, le=5000)
    threshold: float = Field(
        default=0.015,
        description="Return threshold for bullish/bearish labeling (e.g. 0.015 = 1.5%)",
    )
    label_mode: Literal["ternary", "binary", "regression"] = Field(
        default="ternary",
        description="Target engineering mode: ternary, binary, or regression",
    )
    neutral_zone_threshold: float | None = Field(
        default=None,
        description="Optional dead-zone around 0 for binary target mode",
    )


class PredictRequest(BaseModel):
    """Request body for running inference."""

    symbol: str = Field(default="HBAR/USDT")
    timeframe: str = Field(default="1h")
    model_type: str = Field(
        default="ensemble",
        examples=["xgboost", "lightgbm", "ensemble"],
    )
