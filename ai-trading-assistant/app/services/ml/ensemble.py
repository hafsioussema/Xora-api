"""
Ensemble prediction service.
Combines predictions from multiple models using soft voting.
"""
import structlog

from motor.motor_asyncio import AsyncIOMotorDatabase
from app.services.ml.inference import load_model, predict_single
from app.services.ml.training import LABEL_MAP

logger = structlog.get_logger(__name__)


async def ensemble_predict(
    db: AsyncIOMotorDatabase,
    model_versions: list[dict],
    features: dict[str, float | None],
) -> dict:
    """
    Run ensemble prediction using soft voting across multiple models.

    Each model produces class probabilities; the ensemble averages them
    and selects the class with highest average probability.

    Args:
        model_versions: List of model version docs from MongoDB
        features: The feature dict for the current timestamp

    Returns:
        {
            "prediction": "bullish" | "bearish" | "neutral",
            "confidence": float,
            "probabilities": {"bullish": ..., ...},
            "model_votes": [{"model": ..., "prediction": ..., "confidence": ...}, ...],
            "models_used": int,
        }
    """
    if not model_versions:
        return {
            "prediction": "neutral",
            "confidence": 0.0,
            "probabilities": {"bullish": 0.33, "neutral": 0.34, "bearish": 0.33},
            "model_votes": [],
            "models_used": 0,
        }

    # Collect predictions from all models
    votes = []
    weighted_probas: dict[str, float] = {"bullish": 0.0, "neutral": 0.0, "bearish": 0.0}
    total_weight = 0.0

    for mv in model_versions:
        try:
            model = await load_model(db, mv.get("gridfs_id"), mv["version_id"], model_path=mv.get("model_path", ""))
            feature_names = mv.get("feature_names", [])

            result = predict_single(
                model, features, feature_names,
                scaling_stats=mv.get("scaling_stats"),
            )

            votes.append({
                "model": mv["version_id"],
                "model_type": mv["model_type"],
                "prediction": result["prediction"],
                "confidence": result["confidence"],
            })

            metrics = mv.get("metrics", {})
            weight = float(metrics.get("f1_score", metrics.get("accuracy", 1.0)))
            if weight <= 0.0:
                weight = 0.1

            total_weight += weight
            for label in weighted_probas:
                weighted_probas[label] += result["probabilities"].get(label, 0.0) * weight

        except Exception as exc:
            logger.warning("    Model %s failed: %s", mv.get("version_id"), exc)
            continue

    if not votes:
        return {
            "prediction": "neutral",
            "confidence": 0.0,
            "probabilities": {"bullish": 0.33, "neutral": 0.34, "bearish": 0.33},
            "model_votes": [],
            "models_used": 0,
        }

    # Weighted voting: average probabilities scaled by F1/accuracy
    avg_probas = {}
    if total_weight > 0:
        for label in weighted_probas:
            avg_probas[label] = round(weighted_probas[label] / total_weight, 4)
    else:
        avg_probas = {"bullish": 0.33, "neutral": 0.34, "bearish": 0.33}

    # Select winning class
    best_label = max(avg_probas, key=lambda k: avg_probas[k])
    confidence = avg_probas[best_label]

    logger.info(
        "   Ensemble: %s (%.1f%%) from %d models",
        best_label, confidence * 100, len(votes),
    )

    return {
        "prediction": best_label,
        "confidence": confidence,
        "probabilities": avg_probas,
        "model_votes": votes,
        "models_used": len(votes),
    }
