"""
SHAP-based feature importance calculator.
Computes SHAP values for a prediction and returns ranked features.
"""
import structlog
from pathlib import Path

logger = structlog.get_logger(__name__)

_shap_available = False
try:
    import shap
    _shap_available = True
except ImportError:
    logger.info("SHAP not installed — falling back to model-native importance")


def compute_shap_importance(
    model,
    features: dict[str, float | None],
    feature_names: list[str],
    top_k: int = 10,
    prediction_label: str = "neutral",
) -> list[dict]:
    """
    Compute SHAP feature importance for a single prediction.

    Falls back to model-native feature_importances_ if SHAP is unavailable.

    Returns list sorted by |importance|:
        [{"feature_name", "importance", "direction", "value", "interpretation"}, ...]
    """
    # Build feature vector
    row = []
    for name in feature_names:
        val = features.get(name)
        row.append(float(val) if val is not None else 0.0)

    if not row:
        return []

    importances: dict[str, float] = {}

    # Unwrap CalibratedClassifierCV to get base tree estimator for SHAP
    unwrapped_model = model
    if hasattr(model, "calibrated_classifiers_") and model.calibrated_classifiers_:
        cc = model.calibrated_classifiers_[0]
        unwrapped_model = getattr(cc, "estimator", getattr(cc, "base_estimator", unwrapped_model))
    elif hasattr(model, "estimator"):
        unwrapped_model = model.estimator
    elif hasattr(model, "base_estimator"):
        unwrapped_model = model.base_estimator

    if _shap_available:
        importances = _compute_shap(unwrapped_model, [row], feature_names, prediction_label)
    
    if not importances:
        # Fallback: model-native feature importance
        importances = _compute_native_importance(unwrapped_model, feature_names)

    # Build result list sorted by absolute importance
    result = []
    for name in sorted(importances, key=lambda k: abs(importances[k]), reverse=True)[:top_k]:
        imp = importances[name]
        val = features.get(name)
        result.append({
            "feature_name": name,
            "importance": round(abs(imp), 6),
            "direction": "positive" if imp > 0 else "negative" if imp < 0 else "neutral",
            "value": round(float(val), 6) if val is not None else None,
            "interpretation": _interpret_feature(name, val, imp),
        })

    return result


def _compute_shap(
    model, X: list[list[float]], feature_names: list[str], prediction_label: str
) -> dict[str, float]:
    """Compute SHAP values using TreeExplainer."""
    try:
        explainer = shap.TreeExplainer(model)
        shap_values = explainer.shap_values(X)

        # shap_values shape: either (1, n_features) or (n_classes, 1, n_features)
        if isinstance(shap_values, list):
            # Multi-class: pick the class corresponding to prediction
            class_idx = {"bearish": 0, "neutral": 1, "bullish": 2}.get(prediction_label, 1)
            values = shap_values[class_idx][0] if class_idx < len(shap_values) else shap_values[0][0]
        else:
            values = shap_values[0] if len(shap_values.shape) > 1 else shap_values

        return {name: float(values[i]) for i, name in enumerate(feature_names)}

    except Exception as exc:
        logger.warning("SHAP computation failed: %s — using fallback", exc)
        return {}


def _compute_native_importance(model, feature_names: list[str]) -> dict[str, float]:
    """Extract feature importance from model's built-in attribute."""
    importances = {}

    if hasattr(model, "feature_importances_"):
        raw = model.feature_importances_
        total = sum(raw) if sum(raw) > 0 else 1.0
        for i, name in enumerate(feature_names):
            if i < len(raw):
                importances[name] = float(raw[i]) / total
    elif hasattr(model, "coef_"):
        raw = model.coef_
        if len(raw.shape) > 1:
            raw = raw[0]
        for i, name in enumerate(feature_names):
            if i < len(raw):
                importances[name] = float(raw[i])

    return importances


def _interpret_feature(name: str, value: float | None, shap_val: float) -> str:
    """Generate human-readable interpretation of a feature's contribution."""
    if value is None:
        return "No data available"

    direction = "pushing bullish" if shap_val > 0 else "pushing bearish"

    # Specific interpretations for known features
    interpretations = {
        "rsi_14": lambda v: f"RSI={v:.0f} ({'overbought' if v > 70 else 'oversold' if v < 30 else 'neutral'})",
        "macd_histogram": lambda v: f"MACD histogram={'positive' if v > 0 else 'negative'} ({v:.4f})",
        "sentiment_score": lambda v: f"Sentiment={'positive' if v > 0.3 else 'negative' if v < -0.3 else 'neutral'} ({v:.2f})",
        "volatility_20": lambda v: f"Volatility={'high' if v > 0.05 else 'low' if v < 0.02 else 'moderate'} ({v:.4f})",
        "volume_change": lambda v: f"Volume {'surging' if v > 50 else 'declining' if v < -30 else 'stable'} ({v:.1f}%)",
    }

    specific = ""
    for key, fn in interpretations.items():
        if key in name:
            specific = fn(value)
            break

    if specific:
        return f"{specific}, {direction}"
    return f"Value={value:.4f}, {direction}"
