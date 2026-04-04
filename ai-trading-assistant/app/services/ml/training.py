"""
ML Training Pipeline.
Loads features from MongoDB, generates labels, trains XGBoost / LightGBM / LSTM,
evaluates, and saves models to filesystem + metadata to MongoDB.
"""
import logging
import os
import uuid
from collections import defaultdict
from math import isfinite
from datetime import datetime, timezone
from pathlib import Path
from statistics import mean, pstdev

import joblib
from sklearn.base import clone
from sklearn.model_selection import train_test_split
from sklearn.metrics import accuracy_score, f1_score, precision_score, recall_score, brier_score_loss
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression

from app.config import settings
from app.services.ml.splitters import temporal_holdout_indices, purged_walk_forward_indices
from app.services.ml.data_quality import DataQualityValidator
from app.services.ml.feature_scaling import FeatureScaler, handle_missing_values

logger = logging.getLogger(__name__)

LABEL_MAP = {0: "bearish", 1: "neutral", 2: "bullish"}
LABEL_MAP_INV = {"bearish": 0, "neutral": 1, "bullish": 2}
LabelMode = str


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
    label_mode: LabelMode = "ternary",
    neutral_zone_threshold: float | None = None,
    horizon: int = 1,
) -> tuple[list[dict], list[int | float], dict]:
    """
    Generate labels from feature documents.

    For each feature doc at index i, the label is based on the
    close price change between candle i and candle i+horizon:
      ternary: return > +threshold  → Bullish (2)
               return < -threshold  → Bearish (0)
               else                 → Neutral (1)
      binary:  return > +threshold  → Up (1)
               return < -threshold  → Down (0)
               else                 → skip neutral-zone samples
      regression: target is raw future return

    Returns (features_with_labels, labels, report) — trimmed to valid indices.
    """
    if len(feature_docs) < horizon + 1:
        return [], [], {
            "label_mode": label_mode,
            "samples": 0,
            "kept_samples": 0,
            "skipped_samples": 0,
        }

    features_out = []
    labels: list[int | float] = []
    skipped_samples = 0
    neutral_zone = neutral_zone_threshold if neutral_zone_threshold is not None else threshold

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

        if label_mode == "regression":
            label = float(ret)
        elif label_mode == "binary":
            if abs(ret) <= neutral_zone:
                skipped_samples += 1
                continue
            label = 1 if ret > 0 else 0
        else:
            if ret > threshold:
                label = 2  # bullish
            elif ret < -threshold:
                label = 0  # bearish
            else:
                label = 1  # neutral

        features_out.append(current)
        labels.append(label)

    report = {
        "label_mode": label_mode,
        "threshold": threshold,
        "neutral_zone_threshold": neutral_zone,
        "samples": len(feature_docs) - horizon,
        "kept_samples": len(labels),
        "skipped_samples": skipped_samples,
    }
    if labels and label_mode == "regression":
        report["target_return_mean"] = round(float(mean(labels)), 8)
        report["target_return_std"] = round(float(pstdev(labels)) if len(labels) > 1 else 0.0, 8)
        report["target_return_min"] = round(float(min(labels)), 8)
        report["target_return_max"] = round(float(max(labels)), 8)
    elif labels:
        counts: dict[str, int] = {}
        for label in labels:
            key = LABEL_MAP.get(int(label), str(label)) if label_mode != "binary" else str(int(label))
            counts[key] = counts.get(key, 0) + 1
        report["label_distribution"] = counts

    return features_out, labels, report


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


def _subset_feature_matrix(X: list[list[float]], feature_names: list[str], selected_features: list[str]) -> tuple[list[list[float]], list[str]]:
    if not X or not feature_names or not selected_features:
        return X, feature_names

    index_map = {name: idx for idx, name in enumerate(feature_names)}
    selected_indices = [index_map[name] for name in selected_features if name in index_map]
    if not selected_indices:
        return X, feature_names

    X_subset = [[row[idx] for idx in selected_indices] for row in X]
    return X_subset, [feature_names[idx] for idx in selected_indices]


# ─────────────────────────────────────────────────────────────
#  Training Functions
# ─────────────────────────────────────────────────────────────

def train_xgboost(
    X_train: list, y_train: list,
    X_test: list, y_test: list,
    symbol: str, timeframe: str,
    feature_names: list[str],
    label_mode: LabelMode = "ternary",
    target_profile: dict | None = None,
    legacy_split: tuple[list, list, list, list] | None = None,
) -> dict:
    """Train an XGBoost classifier and save to disk."""
    if label_mode == "regression":
        from xgboost import XGBRegressor
    else:
        from xgboost import XGBClassifier

    def _factory():
        if label_mode == "regression":
            return XGBRegressor(
                n_estimators=250,
                max_depth=6,
                learning_rate=0.05,
                objective="reg:squarederror",
                verbosity=0,
                random_state=_training_seed(),
            )
        return XGBClassifier(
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

    model = _factory()

    logger.info("🌳 Training XGBoost (%d samples)…", len(X_train))
    cv_metrics = _compute_cv_metrics(_factory, X_train, y_train)
    model.fit(X_train, y_train)

    # Evaluate
    y_pred = model.predict(X_test)
    if label_mode == "regression":
        metrics = {**_compute_regression_metrics(y_test, y_pred), **cv_metrics}
        calibration_profile = {"enabled": False, "reason": "regression_target_no_probability_calibration"}
        split_comparison = _compute_regression_split_comparison(_factory, X_train, y_train, X_test, y_test, legacy_split)
    else:
        metrics = {**_compute_metrics(y_test, y_pred), **cv_metrics}
        calibration_profile = _build_probability_calibration_profile(model, X_test, y_test)
        split_comparison = _compute_split_comparison(_factory, X_train, y_train, X_test, y_test, legacy_split)

    # Save
    version_id = f"xgboost_v{uuid.uuid4().hex[:8]}"
    model_path = _save_model(model, symbol, "xgboost", version_id)

    return {
        "version_id": version_id,
        "model_type": "xgboost",
        "model_path": model_path,
        "feature_names": feature_names,
        "label_mode": label_mode,
        "target_profile": target_profile or {},
        "hyperparameters": {
            "n_estimators": 200, "max_depth": 6, "learning_rate": 0.1,
        },
        "split_strategy": "temporal_holdout",
        "evaluation_protocol": "purged_walk_forward",
        "split_comparison": split_comparison,
        "probability_calibration": calibration_profile,
        **metrics,
    }


def train_lightgbm(
    X_train: list, y_train: list,
    X_test: list, y_test: list,
    symbol: str, timeframe: str,
    feature_names: list[str],
    label_mode: LabelMode = "ternary",
    target_profile: dict | None = None,
    legacy_split: tuple[list, list, list, list] | None = None,
) -> dict:
    """Train a LightGBM classifier and save to disk."""
    if label_mode == "regression":
        from lightgbm import LGBMRegressor
    else:
        from lightgbm import LGBMClassifier

    def _factory():
        if label_mode == "regression":
            return LGBMRegressor(
                n_estimators=250,
                max_depth=6,
                learning_rate=0.05,
                objective="regression",
                verbose=-1,
                random_state=_training_seed(),
            )
        return LGBMClassifier(
            n_estimators=200,
            max_depth=6,
            learning_rate=0.1,
            objective="multiclass",
            num_class=3,
            verbose=-1,
            random_state=_training_seed(),
        )

    model = _factory()

    logger.info("🌿 Training LightGBM (%d samples)…", len(X_train))
    cv_metrics = _compute_cv_metrics(_factory, X_train, y_train)
    model.fit(X_train, y_train)

    # Evaluate
    y_pred = model.predict(X_test)
    if label_mode == "regression":
        metrics = {**_compute_regression_metrics(y_test, y_pred), **cv_metrics}
        calibration_profile = {"enabled": False, "reason": "regression_target_no_probability_calibration"}
        split_comparison = _compute_regression_split_comparison(_factory, X_train, y_train, X_test, y_test, legacy_split)
    else:
        metrics = {**_compute_metrics(y_test, y_pred), **cv_metrics}
        calibration_profile = _build_probability_calibration_profile(model, X_test, y_test)
        split_comparison = _compute_split_comparison(_factory, X_train, y_train, X_test, y_test, legacy_split)

    # Save
    version_id = f"lightgbm_v{uuid.uuid4().hex[:8]}"
    model_path = _save_model(model, symbol, "lightgbm", version_id)

    return {
        "version_id": version_id,
        "model_type": "lightgbm",
        "model_path": model_path,
        "feature_names": feature_names,
        "label_mode": label_mode,
        "target_profile": target_profile or {},
        "hyperparameters": {
            "n_estimators": 200, "max_depth": 6, "learning_rate": 0.1,
        },
        "split_strategy": "temporal_holdout",
        "evaluation_protocol": "purged_walk_forward",
        "split_comparison": split_comparison,
        "probability_calibration": calibration_profile,
        **metrics,
    }


def train_lstm_placeholder(
    X_train: list, y_train: list,
    X_test: list, y_test: list,
    symbol: str, timeframe: str,
    feature_names: list[str],
    label_mode: LabelMode = "ternary",
    target_profile: dict | None = None,
    legacy_split: tuple[list, list, list, list] | None = None,
) -> dict:
    """
    LSTM placeholder — uses a simple sklearn classifier as stand-in.
    Replace with a real Keras/PyTorch LSTM when ready.
    """
    if label_mode == "regression":
        from sklearn.ensemble import GradientBoostingRegressor
    else:
        from sklearn.ensemble import GradientBoostingClassifier

    logger.info("🧠 Training LSTM placeholder (%d samples)…", len(X_train))

    def _factory():
        if label_mode == "regression":
            return GradientBoostingRegressor(
                n_estimators=100, max_depth=4, random_state=_training_seed(),
            )
        return GradientBoostingClassifier(
            n_estimators=100, max_depth=4, random_state=_training_seed(),
        )

    model = _factory()
    cv_metrics = _compute_cv_metrics(_factory, X_train, y_train)
    model.fit(X_train, y_train)

    y_pred = model.predict(X_test)
    if label_mode == "regression":
        metrics = {**_compute_regression_metrics(y_test, y_pred), **cv_metrics}
        calibration_profile = {"enabled": False, "reason": "regression_target_no_probability_calibration"}
        split_comparison = _compute_regression_split_comparison(_factory, X_train, y_train, X_test, y_test, legacy_split)
    else:
        metrics = {**_compute_metrics(y_test, y_pred), **cv_metrics}
        calibration_profile = _build_probability_calibration_profile(model, X_test, y_test)
        split_comparison = _compute_split_comparison(_factory, X_train, y_train, X_test, y_test, legacy_split)

    version_id = f"lstm_v{uuid.uuid4().hex[:8]}"
    model_path = _save_model(model, symbol, "lstm", version_id)

    return {
        "version_id": version_id,
        "model_type": "lstm",
        "model_path": model_path,
        "feature_names": feature_names,
        "label_mode": label_mode,
        "target_profile": target_profile or {},
        "hyperparameters": {"type": "placeholder_gradient_boosting"},
        "split_strategy": "temporal_holdout",
        "evaluation_protocol": "purged_walk_forward",
        "split_comparison": split_comparison,
        "probability_calibration": calibration_profile,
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


def _compute_regression_metrics(y_true: list, y_pred: list) -> dict:
    errors = [float(pred) - float(actual) for actual, pred in zip(y_true, y_pred)]
    abs_errors = [abs(error) for error in errors]
    mse = sum(error * error for error in errors) / len(errors) if errors else 0.0
    rmse = mse ** 0.5
    mae = sum(abs_errors) / len(abs_errors) if abs_errors else 0.0
    actual_mean = mean([float(v) for v in y_true]) if y_true else 0.0
    ss_tot = sum((float(v) - actual_mean) ** 2 for v in y_true)
    ss_res = sum((float(t) - float(p)) ** 2 for t, p in zip(y_true, y_pred))
    r2 = 1.0 - (ss_res / ss_tot) if ss_tot > 0 else 0.0
    direction_hits = 0
    for actual, pred in zip(y_true, y_pred):
        if (float(actual) >= 0 and float(pred) >= 0) or (float(actual) < 0 and float(pred) < 0):
            direction_hits += 1
    directional_accuracy = direction_hits / len(y_true) if y_true else 0.0
    return {
        "rmse": round(float(rmse), 6),
        "mae": round(float(mae), 6),
        "r2_score": round(float(r2), 6),
        "directional_accuracy": round(float(directional_accuracy), 4),
        "training_samples": len(y_true),
    }


def _select_stable_features(
    X_train: list[list[float]],
    y_train: list[int],
    feature_names: list[str],
) -> tuple[list[list[float]], list[str], dict]:
    """Select stable features by tracking importance across temporal folds."""
    if not X_train or not y_train or not feature_names:
        return X_train, feature_names, {
            "enabled": False,
            "reason": "empty_training_set",
            "selected_features": feature_names,
            "removed_features": [],
        }

    try:
        from xgboost import XGBClassifier
    except Exception as exc:
        return X_train, feature_names, {
            "enabled": False,
            "reason": f"xgboost_unavailable:{exc}",
            "selected_features": feature_names,
            "removed_features": [],
        }

    requested_folds = max(3, int(settings.training_cv_folds))
    purge_gap = max(0, int(getattr(settings, "training_cv_purge_gap", 1)))
    splits = purged_walk_forward_indices(
        n_samples=len(X_train),
        n_splits=requested_folds,
        purge_gap=purge_gap,
        min_train_size=30,
    )
    if not splits:
        return X_train, feature_names, {
            "enabled": False,
            "reason": "insufficient_samples_for_stability_selection",
            "selected_features": feature_names,
            "removed_features": [],
        }

    fold_importances: list[list[float]] = []
    fold_selected_counts = 0

    def _factory():
        return XGBClassifier(
            n_estimators=80,
            max_depth=4,
            learning_rate=0.08,
            objective="multi:softprob",
            num_class=3,
            eval_metric="mlogloss",
            use_label_encoder=False,
            verbosity=0,
            random_state=_training_seed(),
        )

    for split in splits:
        X_tr = [X_train[i] for i in split.train_idx]
        y_tr = [y_train[i] for i in split.train_idx]
        X_val = [X_train[i] for i in split.test_idx]
        if len(set(y_tr)) < 2 or not X_val:
            continue

        model = _factory()
        model.fit(X_tr, y_tr)
        importances = getattr(model, "feature_importances_", None)
        if importances is None:
            continue

        importances_list = [float(v) for v in importances]
        total_importance = sum(importances_list)
        if total_importance <= 0:
            continue
        normalized = [value / total_importance for value in importances_list]
        fold_importances.append(normalized)
        fold_selected_counts += 1

    if not fold_importances:
        return X_train, feature_names, {
            "enabled": False,
            "reason": "no_fold_importances",
            "selected_features": feature_names,
            "removed_features": [],
        }

    n_features = len(feature_names)
    per_feature_values: dict[str, list[float]] = defaultdict(list)
    for fold in fold_importances:
        for idx, feature_name in enumerate(feature_names):
            if idx < len(fold):
                per_feature_values[feature_name].append(float(fold[idx]))

    stats: list[dict] = []
    for feature_name in feature_names:
        values = per_feature_values.get(feature_name, [])
        mean_importance = mean(values) if values else 0.0
        std_importance = pstdev(values) if len(values) > 1 else 0.0
        active_folds = sum(1 for value in values if value > 0.0)
        stability_ratio = active_folds / max(1, len(fold_importances))
        stability_score = stability_ratio / (1.0 + std_importance)
        stats.append(
            {
                "feature": feature_name,
                "mean_importance": round(mean_importance, 8),
                "std_importance": round(std_importance, 8),
                "stability_ratio": round(stability_ratio, 4),
                "stability_score": round(stability_score, 4),
                "active_folds": int(active_folds),
            }
        )

    stats_sorted = sorted(stats, key=lambda item: (item["stability_score"], item["mean_importance"]), reverse=True)
    mean_importance_values = [item["mean_importance"] for item in stats_sorted]
    importance_floor = max(1e-6, float(mean(mean_importance_values)) * 0.5 if mean_importance_values else 1e-6)
    selection_floor = max(0.35, float(getattr(settings, "training_feature_stability_threshold", 0.55)))

    selected_features = [
        item["feature"]
        for item in stats_sorted
        if item["mean_importance"] >= importance_floor and item["stability_score"] >= selection_floor
    ]

    if not selected_features:
        selected_features = [item["feature"] for item in stats_sorted[: max(8, n_features // 2)]]

    selected_set = set(selected_features)
    removed_features = [feature for feature in feature_names if feature not in selected_set]
    X_selected, selected_feature_names = _subset_feature_matrix(X_train, feature_names, selected_features)

    report = {
        "enabled": True,
        "folds_used": len(fold_importances),
        "selected_features": selected_feature_names,
        "selected_count": len(selected_feature_names),
        "removed_features": removed_features,
        "removed_count": len(removed_features),
        "importance_floor": round(importance_floor, 8),
        "selection_floor": round(selection_floor, 4),
        "features_ranked": stats_sorted,
    }
    return X_selected, selected_feature_names, report


def _safe_probability(p: float) -> float:
    p = float(p)
    if not isfinite(p):
        return 0.5
    return max(1e-6, min(1 - 1e-6, p))


def _extract_raw_probabilities(model, X: list[list[float]]) -> list[list[float]]:
    if not X:
        return []

    if hasattr(model, "predict_proba"):
        raw = model.predict_proba(X)
        return [[float(v) for v in row] for row in raw]

    preds = model.predict(X)
    out: list[list[float]] = []
    for label in preds:
        row = [0.0, 0.0, 0.0]
        idx = int(label)
        if 0 <= idx < 3:
            row[idx] = 1.0
        out.append(row)
    return out


def _build_probability_calibration_profile(model, X_valid: list, y_valid: list[int]) -> dict:
    """Build one-vs-rest calibration profiles per class using Platt and Isotonic, selecting best Brier score."""
    if not X_valid or not y_valid:
        return {"enabled": False, "reason": "empty_validation_set"}

    raw_probas = _extract_raw_probabilities(model, X_valid)
    if not raw_probas:
        return {"enabled": False, "reason": "missing_probabilities"}

    class_profiles: dict[str, dict] = {}

    for class_idx, class_name in LABEL_MAP.items():
        p_raw = [_safe_probability(row[class_idx] if class_idx < len(row) else 0.0) for row in raw_probas]
        y_bin = [1 if int(y) == class_idx else 0 for y in y_valid]

        if len(set(y_bin)) < 2:
            class_profiles[class_name] = {
                "method": "identity",
                "brier_raw": None,
                "brier_calibrated": None,
                "reason": "single_class_in_validation",
            }
            continue

        brier_raw = float(brier_score_loss(y_bin, p_raw))
        best_method = "identity"
        best_brier = brier_raw
        best_params: dict = {}

        # Platt scaling on raw probabilities.
        try:
            lr = LogisticRegression(solver="lbfgs", max_iter=500, random_state=_training_seed())
            X_lr = [[p] for p in p_raw]
            lr.fit(X_lr, y_bin)
            p_platt = [float(v) for v in lr.predict_proba(X_lr)[:, 1]]
            brier_platt = float(brier_score_loss(y_bin, p_platt))
            if brier_platt < best_brier:
                best_method = "platt"
                best_brier = brier_platt
                best_params = {
                    "coef": float(lr.coef_[0][0]),
                    "intercept": float(lr.intercept_[0]),
                }
        except Exception:
            pass

        # Isotonic regression on raw probabilities.
        try:
            iso = IsotonicRegression(out_of_bounds="clip")
            iso.fit(p_raw, y_bin)
            p_iso = [float(v) for v in iso.predict(p_raw)]
            brier_iso = float(brier_score_loss(y_bin, p_iso))
            if brier_iso < best_brier:
                best_method = "isotonic"
                best_brier = brier_iso
                best_params = {
                    "x_thresholds": [float(v) for v in getattr(iso, "X_thresholds_", [])],
                    "y_thresholds": [float(v) for v in getattr(iso, "y_thresholds_", [])],
                }
        except Exception:
            pass

        class_profiles[class_name] = {
            "method": best_method,
            "brier_raw": round(brier_raw, 6),
            "brier_calibrated": round(best_brier, 6),
            "params": best_params,
        }

    return {
        "enabled": True,
        "scheme": "ovr_probability_calibration",
        "classes": [LABEL_MAP[idx] for idx in sorted(LABEL_MAP.keys())],
        "calibration_set_samples": len(y_valid),
        "class_profiles": class_profiles,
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
    except Exception as exc:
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
    except Exception as exc:
        out["legacy_split"]["error"] = str(exc)

    return out


def _compute_regression_split_comparison(
    model_factory,
    X_train_new: list,
    y_train_new: list,
    X_test_new: list,
    y_test_new: list,
    legacy_split: tuple[list, list, list, list] | None,
) -> dict:
    """Compare temporal split performance vs previous random split for regression targets."""
    out: dict = {
        "new_split": {
            "method": "temporal_holdout",
            "train_samples": len(y_train_new),
            "test_samples": len(y_test_new),
        },
        "legacy_split": {
            "method": "random_shuffle",
            "available": legacy_split is not None,
        },
    }

    try:
        model_new = clone(model_factory())
        model_new.fit(X_train_new, y_train_new)
        y_pred_new = model_new.predict(X_test_new)
        out["new_split"].update(_compute_regression_metrics(y_test_new, y_pred_new))
    except Exception as exc:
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
        out["legacy_split"].update(_compute_regression_metrics(y_test_old, y_pred_old))
    except Exception as exc:
        out["legacy_split"]["error"] = str(exc)

    return out


def _build_training_profile(X: list[list[float]], labels: list[int | float], feature_names: list[str]) -> dict:
    """Create baseline profile for post-training drift monitoring."""
    if not X or not labels:
        return {
            "feature_stats": {},
            "label_distribution": {},
            "drift_threshold_zscore": settings.drift_zscore_threshold,
        }

    label_distribution = {}
    if all(isinstance(label, int) for label in labels):
        label_distribution = {
            LABEL_MAP.get(int(label), str(label)): round(labels.count(label) / len(labels), 4)
            for label in sorted(set(labels))
        }
    else:
        label_distribution = {
            "mean": round(float(mean(labels)), 8),
            "std": round(float(pstdev(labels)) if len(labels) > 1 else 0.0, 8),
            "min": round(float(min(labels)), 8),
            "max": round(float(max(labels)), 8),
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
    label_mode: LabelMode = "ternary",
    neutral_zone_threshold: float | None = None,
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
    labeled_docs, labels, target_profile = generate_labels(
        feature_docs,
        threshold=threshold,
        label_mode=label_mode,
        neutral_zone_threshold=neutral_zone_threshold,
    )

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
        logger.warning("⚠️  Data quality issues detected: %s", quality_report.checks_failed)
    label_report = validator.validate_labels(labels)
    if not label_report.is_valid():
        logger.warning("⚠️  Label quality issues: %s", label_report.checks_failed)
    
    # Handle missing values in features (Phase 2 Week 5)
    X = handle_missing_values(X, feature_names, method="forward_fill")

    # New split (chronological holdout)
    split = temporal_holdout_indices(len(X), test_size)
    X_train = [X[i] for i in split.train_idx]
    X_test = [X[i] for i in split.test_idx]
    y_train = [labels[i] for i in split.train_idx]
    y_test = [labels[i] for i in split.test_idx]

    # Feature stability selection over time: remove unstable features before final training.
    if label_mode == "regression":
        X_train_selected = X_train
        X_test_selected = X_test
        selected_feature_names = feature_names
        feature_selection_report = {
            "enabled": False,
            "reason": "regression_target_uses_full_feature_set",
            "selected_features": feature_names,
            "removed_features": [],
        }
        logger.info("🔎 Feature stability selection disabled for regression target mode")
    else:
        X_train_selected, selected_feature_names, feature_selection_report = _select_stable_features(
            X_train,
            y_train,
            feature_names,
        )
        X_test_selected, _ = _subset_feature_matrix(X_test, feature_names, selected_feature_names)
        _X_selected, selected_feature_names = _subset_feature_matrix(X, feature_names, selected_feature_names)

        if feature_selection_report.get("enabled"):
            logger.info(
                "🔎 Feature stability selection: kept %d / %d features (removed %d)",
                len(selected_feature_names),
                len(feature_names),
                len(feature_names) - len(selected_feature_names),
            )
        else:
            logger.info("🔎 Feature stability selection disabled: %s", feature_selection_report.get("reason"))
    
    # Feature scaling (Phase 2 Week 5)
    scaler = FeatureScaler(method="standard")
    scaler.fit(X_train_selected, selected_feature_names)
    X_train_scaled = scaler.transform(X_train_selected, selected_feature_names, handle_missing="mean")
    X_test_scaled = scaler.transform(X_test_selected, selected_feature_names, handle_missing="mean")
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

    if label_mode == "regression":
        logger.info(
            "  📊 Dataset: %d train / %d test | Target mode: regression | split=temporal_holdout",
            len(X_train),
            len(X_test),
        )
    else:
        logger.info(
            "  📊 Dataset: %d train / %d test | Labels: %s | split=temporal_holdout",
            len(X_train), len(X_test),
            {LABEL_MAP[k]: labels.count(k) for k in set(labels) if isinstance(k, int)},
        )

    # Train each model (using scaled data)
    results = []
    for mt in model_types:
        trainer = TRAINERS.get(mt)
        if not trainer:
            logger.warning("  ⚠️  Unknown model type: %s — skipping", mt)
            continue

        try:
            result = trainer(
                X_train_scaled, y_train, X_test_scaled, y_test,
                symbol, timeframe, selected_feature_names,
                label_mode=label_mode,
                target_profile=target_profile,
                legacy_split=legacy_split,
            )
            # Add scaling metadata to result
            result["scaling_method"] = scaling_stats["method"]
            result["scaling_stats"] = scaling_stats
            result["data_quality_report"] = quality_report.summary_dict()
            result["test_samples"] = len(X_test)
            result["training_profile"] = training_profile
            result["feature_selection_report"] = feature_selection_report
            result["target_profile"] = target_profile
            result["split_details"] = {
                "strategy": "temporal_holdout",
                "train_start": 0,
                "train_end": len(X_train) - 1,
                "test_start": len(X_train),
                "test_end": len(X_train) + len(X_test) - 1,
            }
            results.append(result)
            if label_mode == "regression":
                logger.info(
                    "  ✅ %s trained — rmse=%.4f, mae=%.4f, r2=%.3f",
                    mt,
                    result["rmse"],
                    result["mae"],
                    result["r2_score"],
                )
            else:
                logger.info(
                    "  ✅ %s trained — accuracy=%.3f, f1=%.3f",
                    mt, result["accuracy"], result["f1_score"],
                )
        except Exception as exc:
            logger.error("  ❌ %s training failed: %s", mt, exc, exc_info=True)

    return results
