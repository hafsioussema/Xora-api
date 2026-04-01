"""
ML Inference Service.
Loads saved models from filesystem and runs predictions.
"""
import logging
from pathlib import Path

import joblib

from app.services.ml.training import LABEL_MAP

logger = logging.getLogger(__name__)

# In-memory model cache: {version_id: model}
_model_cache: dict[str, object] = {}


def load_model(model_path: str, version_id: str) -> object:
    """
    Load a model from filesystem, with in-memory caching.
    """
    if version_id in _model_cache:
        return _model_cache[version_id]

    path = Path(model_path)
    if not path.exists():
        raise FileNotFoundError(f"Model file not found: {model_path}")

    model = joblib.load(path)
    _model_cache[version_id] = model
    logger.info("🔄 Loaded model %s from %s", version_id, model_path)
    return model


def predict_single(
    model,
    features: dict[str, float | None],
    feature_names: list[str],
) -> dict:
    """
    Run a single prediction using a loaded model.

    Returns:
        {
            "prediction": "bullish" | "bearish" | "neutral",
            "confidence": float,
            "probabilities": {"bullish": ..., "bearish": ..., "neutral": ...}
        }
    """
    # Build feature vector in the correct order
    row = []
    for name in feature_names:
        val = features.get(name)
        row.append(float(val) if val is not None else 0.0)

    # Predict probabilities
    if hasattr(model, "predict_proba"):
        probas = model.predict_proba([row])[0]
    else:
        # Fallback: hard prediction
        pred_label = int(model.predict([row])[0])
        probas = [0.0, 0.0, 0.0]
        probas[pred_label] = 1.0

    # Map to labels
    probabilities = {}
    for idx, label_name in LABEL_MAP.items():
        if idx < len(probas):
            probabilities[label_name] = round(float(probas[idx]), 4)

    # Best class
    best_idx = max(range(len(probas)), key=lambda i: probas[i])
    prediction = LABEL_MAP.get(best_idx, "neutral")
    confidence = round(float(probas[best_idx]), 4)

    return {
        "prediction": prediction,
        "confidence": confidence,
        "probabilities": probabilities,
    }


def clear_cache(version_id: str | None = None) -> None:
    """Clear one or all cached models."""
    if version_id:
        _model_cache.pop(version_id, None)
    else:
        _model_cache.clear()
    logger.info("🧹 Model cache cleared: %s", version_id or "all")
