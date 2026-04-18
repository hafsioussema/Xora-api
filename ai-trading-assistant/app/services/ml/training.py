"""
ML Training Pipeline.
Loads features from MongoDB, generates labels, trains XGBoost / LightGBM / LSTM,
evaluates, and saves models to filesystem + metadata to MongoDB.
"""
import structlog
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean, pstdev

import joblib
from sklearn.base import clone
from sklearn.model_selection import train_test_split
from sklearn.calibration import CalibratedClassifierCV
from sklearn.metrics import accuracy_score, f1_score, precision_score, recall_score

from app.config import settings
from app.services.ml.splitters import temporal_holdout_indices, purged_walk_forward_indices
from app.services.ml.data_quality import DataQualityValidator
from app.services.ml.feature_scaling import FeatureScaler, handle_missing_values

logger = structlog.get_logger(__name__)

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
    Generate 3-class labels dynamically based on dataset volatility.
    Calculates future returns, grabs the 33rd and 67th percentiles
    to form equal buckets for Bearish (0), Neutral (1), and Bullish (2).
    """
    import numpy as np
    
    feature_docs = sorted(feature_docs, key=lambda d: d.get("timestamp", ""))

    if len(feature_docs) < horizon + 1:
        return [], []

    valid_returns = []
    pairs = []

    for i in range(len(feature_docs) - horizon):
        current = feature_docs[i]
        future = feature_docs[i + horizon]

        current_close = current.get("features", {}).get("close_lag_1")
        future_close = future.get("features", {}).get("close_lag_1")

        if current_close is None or future_close is None or current_close == 0:
            continue

        ret = (future_close - current_close) / current_close
        valid_returns.append(ret)
        pairs.append((current, ret))

    if not valid_returns:
        return [], []

    # Dynamic percentiles
    p33 = np.percentile(valid_returns, 33)
    p67 = np.percentile(valid_returns, 67)

    features_out = []
    labels = []

    for doc, ret in pairs:
        if ret > p67:
            label = 2  # bullish
        elif ret < p33:
            label = 0  # bearish
        else:
            label = 1  # neutral

        features_out.append(doc)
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
    legacy_split: tuple[list, list, list, list] | None = None,
) -> dict:
    """Train an XGBoost classifier and save to disk."""
    from xgboost import XGBClassifier

    from sklearn.model_selection import GridSearchCV

    def _get_calibrated_best_estimator(X, y):
        base = XGBClassifier(
            objective="multi:softprob",
            num_class=3,
            eval_metric="mlogloss",
            use_label_encoder=False,
            verbosity=0,
            random_state=_training_seed(),
        )
        param_grid = {
            "max_depth": [4, 6],
            "n_estimators": [100, 200],
            "learning_rate": [0.05, 0.1]
        }
        search = GridSearchCV(base, param_grid, cv=3, scoring="f1_weighted", n_jobs=-1)
        search.fit(X, y)
        return search, CalibratedClassifierCV(estimator=search.best_estimator_, method="sigmoid", cv=3)

    logger.info(" Tuning and Training XGBoost (%d samples)…", len(X_train))
    search_cv, model = _get_calibrated_best_estimator(X_train, y_train)
    
    def _factory():
        return CalibratedClassifierCV(estimator=search_cv.best_estimator_, method="sigmoid", cv=3)
        
    cv_metrics = _compute_cv_metrics(_factory, X_train, y_train)
    model.fit(X_train, y_train)

    # Evaluate
    y_pred = model.predict(X_test)
    metrics = {**_compute_metrics(y_test, y_pred), **cv_metrics}
    split_comparison = _compute_split_comparison(_factory, X_train, y_train, X_test, y_test, legacy_split)

    # Save
    version_id = f"xgboost_v{uuid.uuid4().hex[:8]}"
    model_path = _save_model(model, symbol, "xgboost", version_id)

    return {
        "version_id": version_id,
        "model_type": "xgboost",
        "model_path": model_path,
        "feature_names": feature_names,
        "hyperparameters": {
            **search_cv.best_params_,
            "tuned": True
        },
        "split_strategy": "temporal_holdout",
        "evaluation_protocol": "purged_walk_forward",
        "split_comparison": split_comparison,
        **metrics,
    }


def train_lightgbm(
    X_train: list, y_train: list,
    X_test: list, y_test: list,
    symbol: str, timeframe: str,
    feature_names: list[str],
    legacy_split: tuple[list, list, list, list] | None = None,
) -> dict:
    """Train a LightGBM classifier and save to disk."""
    from lightgbm import LGBMClassifier

    from sklearn.model_selection import GridSearchCV

    def _get_calibrated_best_estimator(X, y):
        base = LGBMClassifier(
            objective="multiclass",
            num_class=3,
            verbose=-1,
            random_state=_training_seed(),
        )
        param_grid = {
            "max_depth": [4, 6],
            "n_estimators": [100, 200],
            "learning_rate": [0.05, 0.1]
        }
        search = GridSearchCV(base, param_grid, cv=3, scoring="f1_weighted", n_jobs=-1)
        search.fit(X, y)
        return search, CalibratedClassifierCV(estimator=search.best_estimator_, method="sigmoid", cv=3)

    logger.info(" Tuning and Training LightGBM (%d samples)…", len(X_train))
    search_cv, model = _get_calibrated_best_estimator(X_train, y_train)
    
    def _factory():
        return CalibratedClassifierCV(estimator=search_cv.best_estimator_, method="sigmoid", cv=3)
        
    cv_metrics = _compute_cv_metrics(_factory, X_train, y_train)
    model.fit(X_train, y_train)

    # Evaluate
    y_pred = model.predict(X_test)
    metrics = {**_compute_metrics(y_test, y_pred), **cv_metrics}
    split_comparison = _compute_split_comparison(_factory, X_train, y_train, X_test, y_test, legacy_split)

    # Save
    version_id = f"lightgbm_v{uuid.uuid4().hex[:8]}"
    model_path = _save_model(model, symbol, "lightgbm", version_id)

    return {
        "version_id": version_id,
        "model_type": "lightgbm",
        "model_path": model_path,
        "feature_names": feature_names,
        "hyperparameters": {
            **search_cv.best_params_,
            "tuned": True
        },
        "split_strategy": "temporal_holdout",
        "evaluation_protocol": "purged_walk_forward",
        "split_comparison": split_comparison,
        **metrics,
    }


def train_gradient_boosting_alt(
    X_train: list, y_train: list,
    X_test: list, y_test: list,
    symbol: str, timeframe: str,
    feature_names: list[str],
    legacy_split: tuple[list, list, list, list] | None = None,
) -> dict:
    """
    Gradient Boosting alternative model — provides ensemble diversity.
    Uses sklearn GradientBoostingClassifier as a third model type
    alongside XGBoost and LightGBM.
    """
    from sklearn.ensemble import GradientBoostingClassifier

    logger.info(" Training GradientBoosting alt (%d samples)…", len(X_train))

    def _factory():
        base = GradientBoostingClassifier(
            n_estimators=100, max_depth=4, random_state=_training_seed(),
        )
        return CalibratedClassifierCV(estimator=base, method='sigmoid', cv=3)

    model = _factory()
    cv_metrics = _compute_cv_metrics(_factory, X_train, y_train)
    model.fit(X_train, y_train)

    y_pred = model.predict(X_test)
    metrics = {**_compute_metrics(y_test, y_pred), **cv_metrics}
    split_comparison = _compute_split_comparison(_factory, X_train, y_train, X_test, y_test, legacy_split)

    version_id = f"gboost_v{uuid.uuid4().hex[:8]}"
    model_path = _save_model(model, symbol, "gradient_boosting", version_id)

    return {
        "version_id": version_id,
        "model_type": "gradient_boosting",
        "model_path": model_path,
        "feature_names": feature_names,
        "hyperparameters": {"type": "sklearn_gradient_boosting", "n_estimators": 100, "max_depth": 4},
        "split_strategy": "temporal_holdout",
        "evaluation_protocol": "purged_walk_forward",
        "split_comparison": split_comparison,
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


def _compute_cv_metrics(model_factory, X_train: list, y_train: list) -> dict:
    """Compute purged walk-forward CV metrics on chronological training data."""
    if not X_train or not y_train:
        return {"cv_enabled": False}

    requested_folds = max(2, int(settings.training_cv_folds))
    purge_gap = max(0, int(getattr(settings, "training_cv_purge_gap", 1)))
    splits = purged_walk_forward_indices(
        n_samples=len(X_train),
        n_splits=requested_folds,
        purge_gap=purge_gap,
        min_train_size=20,
    )
    if not splits:
        return {"cv_enabled": False, "cv_reason": "insufficient_samples_for_walk_forward"}

    acc_scores: list[float] = []
    f1_scores: list[float] = []
    for split in splits:
        fold_model = clone(model_factory())
        X_tr = [X_train[i] for i in split.train_idx]
        y_tr = [y_train[i] for i in split.train_idx]
        X_te = [X_train[i] for i in split.test_idx]
        y_te = [y_train[i] for i in split.test_idx]

        if len(set(y_tr)) < 2:
            continue

        fold_model.fit(X_tr, y_tr)
        y_pred = fold_model.predict(X_te)
        acc_scores.append(float(accuracy_score(y_te, y_pred)))
        f1_scores.append(float(f1_score(y_te, y_pred, average="weighted", zero_division=0)))

    if not acc_scores:
        return {"cv_enabled": False, "cv_reason": "invalid_folds"}

    return {
        "cv_enabled": True,
        "cv_method": "purged_walk_forward",
        "cv_folds": int(len(acc_scores)),
        "cv_purge_gap": int(purge_gap),
        "cv_accuracy_mean": round(float(mean(acc_scores)), 4),
        "cv_accuracy_std": round(float(pstdev(acc_scores)) if len(acc_scores) > 1 else 0.0, 4),
        "cv_f1_mean": round(float(mean(f1_scores)), 4),
        "cv_f1_std": round(float(pstdev(f1_scores)) if len(f1_scores) > 1 else 0.0, 4),
    }


def _compute_split_comparison(
    model_factory,
    X_train_new: list,
    y_train_new: list,
    X_test_new: list,
    y_test_new: list,
    legacy_split: tuple[list, list, list, list] | None,
) -> dict:
    """Compare temporal split performance vs previous random stratified split."""
    out: dict = {
        "new_split": {
            "method": "temporal_holdout",
            "train_samples": len(y_train_new),
            "test_samples": len(y_test_new),
        },
        "legacy_split": {
            "method": "random_stratified_shuffle",
            "available": legacy_split is not None,
        },
    }

    try:
        model_new = clone(model_factory())
        model_new.fit(X_train_new, y_train_new)
        y_pred_new = model_new.predict(X_test_new)
        out["new_split"].update(_compute_metrics(y_test_new, y_pred_new))
    except (Exception, ValueError, TypeError, KeyError) as exc:
        out["new_split"]["error"] = str(exc)

    if not legacy_split:
        return out

    X_train_old, X_test_old, y_train_old, y_test_old = legacy_split
    out["legacy_split"].update(
        {
            "train_samples": len(y_train_old),
            "test_samples": len(y_test_old),
        }
    )
    try:
        model_old = clone(model_factory())
        model_old.fit(X_train_old, y_train_old)
        y_pred_old = model_old.predict(X_test_old)
        out["legacy_split"].update(_compute_metrics(y_test_old, y_pred_old))
    except (Exception, ValueError, TypeError, KeyError) as exc:
        out["legacy_split"]["error"] = str(exc)

    return out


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
    logger.info("   Model saved to %s", file_path)
    return str(file_path)


# ─────────────────────────────────────────────────────────────
#  Full Training Pipeline
# ─────────────────────────────────────────────────────────────

TRAINERS = {
    "xgboost": train_xgboost,
    "lightgbm": train_lightgbm,
    "gradient_boosting": train_gradient_boosting_alt,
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
    logger.info(" Starting training pipeline for %s (%s)", symbol, timeframe)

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
    
    # Data quality validation (Phase 2 Week 5)
    validator = DataQualityValidator()
    quality_report = validator.validate_features(X, feature_names)
    if not quality_report.is_valid():
        logger.warning("  Data quality issues detected: %s", quality_report.checks_failed)
    label_report = validator.validate_labels(labels)
    if not label_report.is_valid():
        logger.warning("  Label quality issues: %s", label_report.checks_failed)
    
    # Handle missing values in features (Phase 2 Week 5)
    X = handle_missing_values(X, feature_names, method="forward_fill")

    # New split (chronological holdout)
    split = temporal_holdout_indices(len(X), test_size)
    X_train = [X[i] for i in split.train_idx]
    X_test = [X[i] for i in split.test_idx]
    y_train = [labels[i] for i in split.train_idx]
    y_test = [labels[i] for i in split.test_idx]
    
    # Feature scaling (Phase 2 Week 5)
    scaler = FeatureScaler(method="standard")
    scaler.fit(X_train, feature_names)
    X_train_scaled = scaler.transform(X_train, feature_names, handle_missing="mean")
    X_test_scaled = scaler.transform(X_test, feature_names, handle_missing="mean")
    scaling_stats = scaler.get_statistics_dict()

    # Legacy split for comparison only (not used for production model selection)
    legacy_split: tuple[list, list, list, list] | None = None
    try:
        legacy_split = train_test_split(
            X,
            labels,
            test_size=test_size,
            random_state=_training_seed(),
            stratify=labels,
        )
    except Exception:
        legacy_split = None

    logger.info(
        "   Dataset: %d train / %d test | Labels: %s | split=temporal_holdout",
        len(X_train), len(X_test),
        {LABEL_MAP[k]: labels.count(k) for k in set(labels)},
    )

    # Train each model (using scaled data)
    results = []
    for mt in model_types:
        trainer = TRAINERS.get(mt)
        if not trainer:
            logger.warning("    Unknown model type: %s — skipping", mt)
            continue

        try:
            result = trainer(
                X_train_scaled, y_train, X_test_scaled, y_test,
                symbol, timeframe, feature_names,
                legacy_split,
            )
            # Add scaling metadata to result
            result["scaling_method"] = scaling_stats["method"]
            result["scaling_stats"] = scaling_stats
            result["data_quality_report"] = quality_report.summary_dict()
            result["test_samples"] = len(X_test)
            result["training_profile"] = training_profile
            result["split_details"] = {
                "strategy": "temporal_holdout",
                "train_start": 0,
                "train_end": len(X_train) - 1,
                "test_start": len(X_train),
                "test_end": len(X_train) + len(X_test) - 1,
            }
            results.append(result)
            logger.info(
                "   %s trained — accuracy=%.3f, f1=%.3f",
                mt, result["accuracy"], result["f1_score"],
            )
        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.error("   %s training failed: %s", mt, exc, exc_info=True)

    return results
