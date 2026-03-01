"""
ML Training Pipeline.
Loads features from MongoDB, generates labels, trains XGBoost / LightGBM / LSTM,
evaluates, and saves models to filesystem + metadata to MongoDB.
"""
import logging
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean, pstdev

import joblib
from sklearn.model_selection import StratifiedKFold, cross_val_score, train_test_split
from sklearn.metrics import accuracy_score, f1_score, precision_score, recall_score

from app.config import settings

logger = logging.getLogger(__name__)

LABEL_MAP = {0: "bearish", 1: "neutral", 2: "bullish"}
LABEL_MAP_INV = {"bearish": 0, "neutral": 1, "bullish": 2}


def _training_seed() -> int | None:
    return settings.training_random_state


def _get_models_dir() -> Path:
    """Get or create the models directory."""
    models_dir = Path(settings.models_dir)
    models_dir.mkdir(parents=True, exist_ok=True)
    return models_dir


# ─────────────────────────────────────────────────────────────
#  Label Generation
# ─────────────────────────────────────────────────────────────

def generate_labels(
    feature_docs: list[dict],
    threshold: float = 0.015,
    horizon: int = 1,
) -> tuple[list[dict], list[int]]:
    """
    Generate 3-class labels from feature documents.

    For each feature doc at index i, the label is based on the
    close price change between candle i and candle i+horizon:
      return > +threshold  → Bullish (2)
      return < -threshold  → Bearish (0)
      else                 → Neutral (1)

    Returns (features_with_labels, labels) — trimmed to valid indices.
    """
    if len(feature_docs) < horizon + 1:
        return [], []

    features_out = []
    labels = []

    for i in range(len(feature_docs) - horizon):
        current = feature_docs[i]
        future = feature_docs[i + horizon]

        current_features = current.get("features", {})
        current_close = current_features.get("close_lag_1")  # most recent close at time of features

        future_features = future.get("features", {})
        future_close = future_features.get("close_lag_1")

        if current_close is None or future_close is None or current_close == 0:
            continue

        ret = (future_close - current_close) / current_close

        if ret > threshold:
            label = 2  # bullish
        elif ret < -threshold:
            label = 0  # bearish
        else:
            label = 1  # neutral

        features_out.append(current)
        labels.append(label)

    return features_out, labels


def _extract_feature_matrix(
    feature_docs: list[dict],
) -> tuple[list[list[float]], list[str]]:
    """
    Convert feature documents to a numeric matrix.
    Returns (X as list of lists, feature_names).
    """
    if not feature_docs:
        return [], []

    # Get feature names from the first doc (consistent across all)
    sample = feature_docs[0].get("features", {})
    feature_names = sorted(sample.keys())

    X = []
    for doc in feature_docs:
        feats = doc.get("features", {})
        row = []
        for name in feature_names:
            val = feats.get(name)
            row.append(float(val) if val is not None else 0.0)
        X.append(row)

    return X, feature_names


# ─────────────────────────────────────────────────────────────
#  Training Functions
# ─────────────────────────────────────────────────────────────

def train_xgboost(
    X_train: list, y_train: list,
    X_test: list, y_test: list,
    symbol: str, timeframe: str,
    feature_names: list[str],
) -> dict:
    """Train an XGBoost classifier and save to disk."""
    from xgboost import XGBClassifier

    model = XGBClassifier(
        n_estimators=200,
        max_depth=6,
        learning_rate=0.1,
        objective="multi:softprob",
        num_class=3,
        eval_metric="mlogloss",
        use_label_encoder=False,
        verbosity=0,
        random_state=_training_seed(),
    )

    logger.info("🌳 Training XGBoost (%d samples)…", len(X_train))
    cv_metrics = _compute_cv_metrics(model, X_train, y_train)
    model.fit(X_train, y_train)

    # Evaluate
    y_pred = model.predict(X_test)
    metrics = {**_compute_metrics(y_test, y_pred), **cv_metrics}

    # Save
    version_id = f"xgboost_v{uuid.uuid4().hex[:8]}"
    model_path = _save_model(model, symbol, "xgboost", version_id)

    return {
        "version_id": version_id,
        "model_type": "xgboost",
        "model_path": model_path,
        "feature_names": feature_names,
        "hyperparameters": {
            "n_estimators": 200, "max_depth": 6, "learning_rate": 0.1,
        },
        **metrics,
    }


def train_lightgbm(
    X_train: list, y_train: list,
    X_test: list, y_test: list,
    symbol: str, timeframe: str,
    feature_names: list[str],
) -> dict:
    """Train a LightGBM classifier and save to disk."""
    from lightgbm import LGBMClassifier

    model = LGBMClassifier(
        n_estimators=200,
        max_depth=6,
        learning_rate=0.1,
        objective="multiclass",
        num_class=3,
        verbose=-1,
        random_state=_training_seed(),
    )

    logger.info("🌿 Training LightGBM (%d samples)…", len(X_train))
    cv_metrics = _compute_cv_metrics(model, X_train, y_train)
    model.fit(X_train, y_train)

    # Evaluate
    y_pred = model.predict(X_test)
    metrics = {**_compute_metrics(y_test, y_pred), **cv_metrics}

    # Save
    version_id = f"lightgbm_v{uuid.uuid4().hex[:8]}"
    model_path = _save_model(model, symbol, "lightgbm", version_id)

    return {
        "version_id": version_id,
        "model_type": "lightgbm",
        "model_path": model_path,
        "feature_names": feature_names,
        "hyperparameters": {
            "n_estimators": 200, "max_depth": 6, "learning_rate": 0.1,
        },
        **metrics,
    }


def train_lstm_placeholder(
    X_train: list, y_train: list,
    X_test: list, y_test: list,
    symbol: str, timeframe: str,
    feature_names: list[str],
) -> dict:
    """
    LSTM placeholder — uses a simple sklearn classifier as stand-in.
    Replace with a real Keras/PyTorch LSTM when ready.
    """
    from sklearn.ensemble import GradientBoostingClassifier

    logger.info("🧠 Training LSTM placeholder (%d samples)…", len(X_train))

    model = GradientBoostingClassifier(
        n_estimators=100, max_depth=4, random_state=_training_seed(),
    )
    cv_metrics = _compute_cv_metrics(model, X_train, y_train)
    model.fit(X_train, y_train)

    y_pred = model.predict(X_test)
    metrics = {**_compute_metrics(y_test, y_pred), **cv_metrics}

    version_id = f"lstm_v{uuid.uuid4().hex[:8]}"
    model_path = _save_model(model, symbol, "lstm", version_id)

    return {
        "version_id": version_id,
        "model_type": "lstm",
        "model_path": model_path,
        "feature_names": feature_names,
        "hyperparameters": {"type": "placeholder_gradient_boosting"},
        **metrics,
    }


# ─────────────────────────────────────────────────────────────
#  Helpers
# ─────────────────────────────────────────────────────────────

def _compute_metrics(y_true: list, y_pred: list) -> dict:
    """Compute classification metrics."""
    return {
        "accuracy": round(accuracy_score(y_true, y_pred), 4),
        "f1_score": round(f1_score(y_true, y_pred, average="weighted", zero_division=0), 4),
        "precision": round(precision_score(y_true, y_pred, average="weighted", zero_division=0), 4),
        "recall": round(recall_score(y_true, y_pred, average="weighted", zero_division=0), 4),
        "training_samples": len(y_true),
    }


def _compute_cv_metrics(model, X_train: list, y_train: list) -> dict:
    """Compute cross-validation metrics when class coverage allows it."""
    if not X_train or not y_train:
        return {"cv_enabled": False}

    class_counts: dict[int, int] = {}
    for label in y_train:
        class_counts[label] = class_counts.get(label, 0) + 1

    if len(class_counts) < 2:
        return {"cv_enabled": False, "cv_reason": "single_class"}

    min_class_count = min(class_counts.values())
    requested_folds = max(2, int(settings.training_cv_folds))
    n_splits = min(requested_folds, min_class_count)
    if n_splits < 2:
        return {"cv_enabled": False, "cv_reason": "insufficient_class_samples"}

    splitter = StratifiedKFold(n_splits=n_splits, shuffle=True, random_state=_training_seed())
    acc_scores = cross_val_score(model, X_train, y_train, cv=splitter, scoring="accuracy")
    f1_scores = cross_val_score(model, X_train, y_train, cv=splitter, scoring="f1_weighted")
    return {
        "cv_enabled": True,
        "cv_folds": int(n_splits),
        "cv_accuracy_mean": round(float(acc_scores.mean()), 4),
        "cv_accuracy_std": round(float(acc_scores.std()), 4),
        "cv_f1_mean": round(float(f1_scores.mean()), 4),
        "cv_f1_std": round(float(f1_scores.std()), 4),
    }


def _build_training_profile(X: list[list[float]], labels: list[int], feature_names: list[str]) -> dict:
    """Create baseline profile for post-training drift monitoring."""
    if not X or not labels:
        return {
            "feature_stats": {},
            "label_distribution": {},
            "drift_threshold_zscore": settings.drift_zscore_threshold,
        }

    label_distribution = {
        LABEL_MAP.get(label, str(label)): round(labels.count(label) / len(labels), 4)
        for label in sorted(set(labels))
    }

    feature_stats: dict[str, dict[str, float]] = {}
    num_features = min(len(feature_names), len(X[0])) if X else 0
    for idx in range(num_features):
        values = [row[idx] for row in X if len(row) > idx]
        if not values:
            continue
        feature_stats[feature_names[idx]] = {
            "mean": round(float(mean(values)), 8),
            "std": round(float(pstdev(values)), 8),
            "min": round(float(min(values)), 8),
            "max": round(float(max(values)), 8),
        }

    return {
        "feature_stats": feature_stats,
        "label_distribution": label_distribution,
        "drift_threshold_zscore": settings.drift_zscore_threshold,
        "samples": len(labels),
    }


def _save_model(model, symbol: str, model_type: str, version_id: str) -> str:
    """Save model to filesystem and return the path."""
    models_dir = _get_models_dir()
    symbol_dir = models_dir / symbol.replace("/", "_")
    symbol_dir.mkdir(parents=True, exist_ok=True)

    file_path = symbol_dir / f"{version_id}.joblib"
    joblib.dump(model, file_path)
    logger.info("  💾 Model saved to %s", file_path)
    return str(file_path)


# ─────────────────────────────────────────────────────────────
#  Full Training Pipeline
# ─────────────────────────────────────────────────────────────

TRAINERS = {
    "xgboost": train_xgboost,
    "lightgbm": train_lightgbm,
    "lstm": train_lstm_placeholder,
}


def run_training_pipeline(
    feature_docs: list[dict],
    symbol: str,
    timeframe: str,
    model_types: list[str],
    test_size: float = 0.2,
    threshold: float = 0.015,
) -> list[dict]:
    """
    Full training pipeline:
    1. Generate labels from feature docs
    2. Extract numeric feature matrix
    3. Train/test split
    4. Train each requested model type
    5. Return list of model metadata dicts
    """
    logger.info("🏋️ Starting training pipeline for %s (%s)", symbol, timeframe)

    # Generate labels
    labeled_docs, labels = generate_labels(feature_docs, threshold)

    if len(labeled_docs) < 50:
        raise ValueError(
            f"Insufficient labeled data: {len(labeled_docs)} samples "
            f"(minimum 50 required). Collect more data first."
        )

    # Extract features
    X, feature_names = _extract_feature_matrix(labeled_docs)
    training_profile = _build_training_profile(X, labels, feature_names)

    # Split
    X_train, X_test, y_train, y_test = train_test_split(
        X, labels, test_size=test_size, random_state=_training_seed(), stratify=labels,
    )

    logger.info(
        "  📊 Dataset: %d train / %d test | Labels: %s",
        len(X_train), len(X_test),
        {LABEL_MAP[k]: labels.count(k) for k in set(labels)},
    )

    # Train each model
    results = []
    for mt in model_types:
        trainer = TRAINERS.get(mt)
        if not trainer:
            logger.warning("  ⚠️  Unknown model type: %s — skipping", mt)
            continue

        try:
            result = trainer(
                X_train, y_train, X_test, y_test,
                symbol, timeframe, feature_names,
            )
            result["test_samples"] = len(X_test)
            result["training_profile"] = training_profile
            results.append(result)
            logger.info(
                "  ✅ %s trained — accuracy=%.3f, f1=%.3f",
                mt, result["accuracy"], result["f1_score"],
            )
        except Exception as exc:
            logger.error("  ❌ %s training failed: %s", mt, exc, exc_info=True)

    return results
