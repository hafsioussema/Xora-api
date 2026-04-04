"""
Ensemble prediction service.
Combines predictions from multiple models using soft voting.
"""
import logging

from app.services.ml.inference import load_model, predict_single
from app.services.ml.training import LABEL_MAP

logger = logging.getLogger(__name__)


def ensemble_predict(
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
    all_probas: dict[str, list[float]] = {"bullish": [], "neutral": [], "bearish": []}

    for mv in model_versions:
        try:
            model = load_model(mv["model_path"], mv["version_id"])
            feature_names = mv.get("feature_names", [])
            calibration_profile = mv.get("probability_calibration")

            result = predict_single(
                model,
                features,
                feature_names,
                calibration_profile=calibration_profile,
                prediction_target=mv.get("prediction_target"),
                apply_volatility_adjustment=True,
            )

            votes.append({
                "model": mv["version_id"],
                "model_type": mv["model_type"],
                "prediction": result["prediction"],
                "confidence": result["confidence"],
            })

            for label in all_probas:
                all_probas[label].append(result["probabilities"].get(label, 0.0))

        except Exception as exc:
            logger.warning("  ⚠️  Model %s failed: %s", mv.get("version_id"), exc)
            continue

    if not votes:
        return {
            "prediction": "neutral",
            "confidence": 0.0,
            "probabilities": {"bullish": 0.33, "neutral": 0.34, "bearish": 0.33},
            "model_votes": [],
            "models_used": 0,
        }

    # Soft voting: average probabilities
    avg_probas = {}
    for label, proba_list in all_probas.items():
        avg_probas[label] = round(sum(proba_list) / len(proba_list), 4) if proba_list else 0.0

    # Select winning class
    best_label = max(avg_probas, key=lambda k: avg_probas[k])
    confidence = avg_probas[best_label]

    logger.info(
        "  🗳️ Ensemble: %s (%.1f%%) from %d models",
        best_label, confidence * 100, len(votes),
    )

    return {
        "prediction": best_label,
        "confidence": confidence,
        "probabilities": avg_probas,
        "model_votes": votes,
        "models_used": len(votes),
    }
