"""
ML Inference Service.
Loads saved models from filesystem and runs predictions.
"""
import logging
import math
from bisect import bisect_right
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
    calibration_profile: dict | None = None,
    prediction_target: dict | None = None,
    apply_volatility_adjustment: bool = True,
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

    target_mode = str((prediction_target or {}).get("label_mode", "ternary")).lower()

    if target_mode == "regression" and not hasattr(model, "predict_proba"):
        raw_value = float(model.predict([row])[0])
        signal = _regression_target_to_signal(raw_value, prediction_target or {})
        prediction = signal["prediction"]
        confidence_raw = signal["confidence_raw"]
        confidence_adjusted = confidence_raw
        volatility_adjustment: dict | None = None
        if apply_volatility_adjustment:
            confidence_adjusted, volatility_adjustment = _apply_volatility_confidence_adjustment(
                confidence=confidence_raw,
                prediction=prediction,
                features=features,
            )
        return {
            "prediction": prediction,
            "confidence": round(float(confidence_adjusted), 4),
            "confidence_raw": confidence_raw,
            "probabilities": signal["probabilities"],
            "class_confidence": signal["probabilities"],
            "raw_probabilities": signal["raw_probabilities"],
            "prediction_value": round(float(raw_value), 8),
            "prediction_target": prediction_target or {},
            "calibration_applied": False,
            "volatility_adjustment": volatility_adjustment,
        }

    # Predict probabilities
    if hasattr(model, "predict_proba"):
        probas = model.predict_proba([row])[0]
    else:
        # Fallback: hard prediction
        pred_label = int(model.predict([row])[0])
        probas = [0.0, 0.0, 0.0]
        probas[pred_label] = 1.0

    probas = [float(v) for v in probas]
    raw_probas = list(probas)

    if calibration_profile:
        probas = _apply_probability_calibration(probas, calibration_profile)

    # Map to labels
    probabilities = {}
    for idx, label_name in LABEL_MAP.items():
        if idx < len(probas):
            probabilities[label_name] = round(float(probas[idx]), 4)

    # Best class
    best_idx = max(range(len(probas)), key=lambda i: probas[i])
    prediction = LABEL_MAP.get(best_idx, "neutral")
    confidence_raw = round(float(probas[best_idx]), 4)

    confidence_adjusted = confidence_raw
    volatility_adjustment: dict | None = None
    if apply_volatility_adjustment:
        confidence_adjusted, volatility_adjustment = _apply_volatility_confidence_adjustment(
            confidence=confidence_raw,
            prediction=prediction,
            features=features,
        )

    return {
        "prediction": prediction,
        "confidence": round(float(confidence_adjusted), 4),
        "confidence_raw": confidence_raw,
        "probabilities": probabilities,
        "class_confidence": probabilities,
        "raw_probabilities": {
            LABEL_MAP.get(i, str(i)): round(float(raw_probas[i]), 4)
            for i in range(min(len(raw_probas), len(LABEL_MAP)))
        },
        "calibration_applied": bool(calibration_profile and calibration_profile.get("enabled")),
        "prediction_target": prediction_target or {},
        "volatility_adjustment": volatility_adjustment,
    }


def _safe_probability(value: float) -> float:
    if not math.isfinite(float(value)):
        return 0.0
    return max(1e-6, min(1 - 1e-6, float(value)))


def _normalize_probabilities(values: list[float]) -> list[float]:
    cleaned = [max(0.0, float(v)) for v in values]
    total = sum(cleaned)
    if total <= 0:
        return [1.0 / len(cleaned)] * len(cleaned)
    return [v / total for v in cleaned]


def _apply_platt(p: float, params: dict) -> float:
    coef = float(params.get("coef", 1.0))
    intercept = float(params.get("intercept", 0.0))
    z = coef * _safe_probability(p) + intercept
    return 1.0 / (1.0 + math.exp(-z))


def _apply_isotonic(p: float, params: dict) -> float:
    x_vals = [float(v) for v in params.get("x_thresholds", [])]
    y_vals = [float(v) for v in params.get("y_thresholds", [])]
    if not x_vals or not y_vals or len(x_vals) != len(y_vals):
        return _safe_probability(p)

    x = _safe_probability(p)
    idx = bisect_right(x_vals, x)
    if idx <= 0:
        return max(0.0, min(1.0, y_vals[0]))
    if idx >= len(x_vals):
        return max(0.0, min(1.0, y_vals[-1]))

    x0, x1 = x_vals[idx - 1], x_vals[idx]
    y0, y1 = y_vals[idx - 1], y_vals[idx]
    if x1 <= x0:
        return max(0.0, min(1.0, y1))
    ratio = (x - x0) / (x1 - x0)
    return max(0.0, min(1.0, y0 + ratio * (y1 - y0)))


def _apply_probability_calibration(probas: list[float], calibration_profile: dict) -> list[float]:
    if not calibration_profile or not calibration_profile.get("enabled"):
        return _normalize_probabilities(probas)

    class_profiles = calibration_profile.get("class_profiles") or {}
    calibrated: list[float] = []

    for idx, raw_p in enumerate(probas):
        label_name = LABEL_MAP.get(idx)
        profile = class_profiles.get(label_name, {}) if label_name else {}
        method = str(profile.get("method", "identity")).lower()
        params = profile.get("params", {}) if isinstance(profile.get("params"), dict) else {}

        if method == "platt":
            p_cal = _apply_platt(raw_p, params)
        elif method == "isotonic":
            p_cal = _apply_isotonic(raw_p, params)
        else:
            p_cal = _safe_probability(raw_p)
        calibrated.append(p_cal)

    return _normalize_probabilities(calibrated)


def _regression_target_to_signal(raw_value: float, prediction_target: dict) -> dict:
    up_threshold = float(prediction_target.get("up_threshold", 0.002))
    down_threshold = float(prediction_target.get("down_threshold", -0.002))
    neutral_band = float(prediction_target.get("neutral_band", max(abs(up_threshold), abs(down_threshold))))

    if raw_value >= up_threshold:
        prediction = "bullish"
        distance = max(0.0, raw_value - up_threshold)
    elif raw_value <= down_threshold:
        prediction = "bearish"
        distance = max(0.0, abs(raw_value - down_threshold))
    else:
        prediction = "neutral"
        distance = max(0.0, neutral_band - abs(raw_value))

    confidence = max(0.05, min(0.98, 0.5 + min(0.45, abs(raw_value) * 10.0)))
    probabilities = {
        "bearish": 0.0,
        "neutral": 0.0,
        "bullish": 0.0,
    }
    if prediction == "bullish":
        probabilities["bullish"] = round(confidence, 4)
        probabilities["neutral"] = round(max(0.0, 1.0 - confidence) * 0.6, 4)
        probabilities["bearish"] = round(max(0.0, 1.0 - probabilities["bullish"] - probabilities["neutral"]), 4)
    elif prediction == "bearish":
        probabilities["bearish"] = round(confidence, 4)
        probabilities["neutral"] = round(max(0.0, 1.0 - confidence) * 0.6, 4)
        probabilities["bullish"] = round(max(0.0, 1.0 - probabilities["bearish"] - probabilities["neutral"]), 4)
    else:
        probabilities["neutral"] = round(confidence, 4)
        residual = round(max(0.0, 1.0 - confidence), 4)
        probabilities["bullish"] = round(residual / 2, 4)
        probabilities["bearish"] = round(max(0.0, residual - probabilities["bullish"]), 4)

    total = sum(probabilities.values()) or 1.0
    normalized = {key: round(value / total, 4) for key, value in probabilities.items()}

    return {
        "prediction": prediction,
        "confidence_raw": round(confidence, 4),
        "distance": round(distance, 8),
        "probabilities": normalized,
        "raw_probabilities": normalized,
    }


def _apply_volatility_confidence_adjustment(
    *,
    confidence: float,
    prediction: str,
    features: dict[str, float | None],
) -> tuple[float, dict | None]:
    """Dampen confidence during high volatility to reduce over-confidence in unstable regimes."""
    vol_raw = features.get("volatility_20")
    if vol_raw is None:
        return confidence, None

    try:
        volatility = abs(float(vol_raw))
    except (TypeError, ValueError):
        return confidence, None

    reference_vol = 0.02
    ratio = max(0.0, min(4.0, volatility / reference_vol if reference_vol > 0 else 1.0))
    penalty = max(0.0, min(0.22, (ratio - 1.0) * 0.07))

    anchor = 0.5 if prediction in ("bullish", "bearish") else 0.45
    adjusted = (confidence * (1.0 - penalty)) + (anchor * penalty)

    return round(max(0.0, min(0.9999, adjusted)), 4), {
        "volatility_20": round(volatility, 6),
        "reference_volatility": reference_vol,
        "volatility_ratio": round(ratio, 4),
        "confidence_penalty": round(penalty, 4),
    }


def clear_cache(version_id: str | None = None) -> None:
    """Clear one or all cached models."""
    if version_id:
        _model_cache.pop(version_id, None)
    else:
        _model_cache.clear()
    logger.info("🧹 Model cache cleared: %s", version_id or "all")
