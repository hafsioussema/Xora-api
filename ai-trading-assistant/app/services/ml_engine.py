"""
ML Engine Orchestrator Service.
Bridges the training pipeline, inference, and ensemble with MongoDB repositories.
"""
import logging
from math import fabs
from datetime import datetime, timezone

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.repositories.features_repo import FeaturesRepository
from app.repositories.predictions_repo import PredictionsRepository
from app.repositories.model_versions_repo import ModelVersionsRepository
from app.services.ml.training import run_training_pipeline
from app.services.ml.inference import load_model, predict_single, clear_cache
from app.services.ml.ensemble import ensemble_predict
from app.services.ml.data_quality import DataQualityValidator
from app.services.ml.feature_scaling import FeatureScaler, handle_missing_values
from app.services.ml.dataset_cache import DatasetCacheManager

logger = logging.getLogger(__name__)


class MLEngineService:
    """Orchestrates model training, inference, and prediction storage."""

    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.features_repo = FeaturesRepository(db)
        self.predictions_repo = PredictionsRepository(db)
        self.model_versions_repo = ModelVersionsRepository(db)

    # ── Training ─────────────────────────────────────────────

    async def train(
        self,
        symbol: str = "HBAR/USDT",
        timeframe: str = "1h",
        model_types: list[str] | None = None,
        test_size: float = 0.2,
        lookback: int = 500,
        threshold: float = 0.015,
    ) -> dict:
        """
        Train one or more models:
        1. Load features from MongoDB
        2. Run training pipeline (label, split, train, evaluate)
        3. Save model metadata to model_versions collection
        4. Return training results
        """
        label_mode: str = "ternary",
        neutral_zone_threshold: float | None = None,
        model_types = model_types or ["xgboost", "lightgbm"]

        # Load feature docs (chronological order)
        feature_docs = await self.features_repo.get_features(
            symbol, timeframe, limit=lookback
        )
        feature_docs = list(reversed(feature_docs))  # oldest first

        if len(feature_docs) < 50:
            return {
                "status": "insufficient_data",
                "symbol": symbol,
                "timeframe": timeframe,
                "features_available": len(feature_docs),
                "features_required": 50,
            }

        # Run training (CPU-bound, synchronous)
        results = run_training_pipeline(
            feature_docs, symbol, timeframe,
            model_types, test_size, threshold,
            label_mode=label_mode,
            neutral_zone_threshold=neutral_zone_threshold,
        )

        # Save model metadata to MongoDB
        saved_versions = []
        for result in results:
            # Deactivate previous versions of this model type
            await self.model_versions_repo.deactivate_previous(
                result["model_type"], symbol, timeframe,
            )

            version_doc = {
                "version_id": result["version_id"],
                "model_type": result["model_type"],
                "symbol": symbol,
                "timeframe": timeframe,
                "accuracy": float(result.get("accuracy") or 0.0),
                "f1_score": float(result.get("f1_score") or 0.0),
                "precision": float(result.get("precision") or 0.0),
                "recall": float(result.get("recall") or 0.0),
                "rmse": result.get("rmse"),
                "mae": result.get("mae"),
                "r2_score": result.get("r2_score"),
                "training_samples": result["training_samples"],
                "test_samples": result["test_samples"],
                "feature_names": result["feature_names"],
                "hyperparameters": result["hyperparameters"],
                "cv_enabled": result.get("cv_enabled", False),
                "cv_folds": result.get("cv_folds"),
                "cv_accuracy_mean": result.get("cv_accuracy_mean"),
                "cv_accuracy_std": result.get("cv_accuracy_std"),
                "cv_f1_mean": result.get("cv_f1_mean"),
                "cv_f1_std": result.get("cv_f1_std"),
                "cv_method": result.get("cv_method"),
                "cv_purge_gap": result.get("cv_purge_gap"),
                "split_strategy": result.get("split_strategy"),
                "split_details": result.get("split_details"),
                "evaluation_protocol": result.get("evaluation_protocol"),
                "split_comparison": result.get("split_comparison"),
                "training_profile": result.get("training_profile", {}),
                "feature_selection_report": result.get("feature_selection_report", {}),
                "probability_calibration": result.get("probability_calibration"),
                "prediction_target": result.get("target_profile", {}),
                "scaling_method": result.get("scaling_method", "standard"),
                "scaling_stats": result.get("scaling_stats"),
                "data_quality_report": result.get("data_quality_report"),
                "model_path": result["model_path"],
                "is_active": True,
                "created_at": datetime.now(timezone.utc),
            }
            await self.model_versions_repo.save_version(version_doc)
            saved_versions.append(version_doc)

            # Clear cached model if it was previously loaded
            clear_cache(result["version_id"])

        return {
            "status": "completed",
            "symbol": symbol,
            "timeframe": timeframe,
            "models_trained": len(saved_versions),
            "results": [
                {
                    "version_id": v["version_id"],
                    "model_type": v["model_type"],
                    "accuracy": v.get("accuracy"),
                    "f1_score": v.get("f1_score"),
                    "rmse": v.get("rmse"),
                    "mae": v.get("mae"),
                }
                for v in saved_versions
            ],
        }

    # ── Prediction ───────────────────────────────────────────

    async def predict(
        self,
        symbol: str = "HBAR/USDT",
        timeframe: str = "1h",
        model_type: str = "ensemble",
    ) -> dict:
        """
        Run inference using the latest active model(s):
        1. Load latest features for the symbol
        2. Load active model(s)
        3. Run prediction (single model or ensemble)
        4. Store prediction in MongoDB
        """
        # Get latest features
        latest_features = await self.features_repo.get_latest(symbol, timeframe)
        if not latest_features:
            return {
                "status": "no_features",
                "message": "No computed features found. Run feature computation first.",
            }

        features = latest_features.get("features", {})

        # Run prediction
        if model_type == "ensemble":
            result = await self._predict_ensemble(symbol, timeframe, features)
        else:
            result = await self._predict_single_model(
                symbol, timeframe, model_type, features
            )

        if result.get("status") == "no_model":
            return result

        # Store prediction
        prediction_doc = {
            "timestamp": datetime.now(timezone.utc),
            "symbol": symbol,
            "timeframe": timeframe,
            "prediction": result["prediction"],
            "confidence": result["confidence"],
            "probabilities": result["probabilities"],
            "model_version": result.get("model_version", "ensemble"),
            "model_type": model_type,
            "features_snapshot": features,
            "created_at": datetime.now(timezone.utc),
        }
        await self.predictions_repo.save_prediction(prediction_doc)

        return {
            "status": "predicted",
            "symbol": symbol,
            "timeframe": timeframe,
            "model_type": model_type,
            **result,
        }

    async def _predict_single_model(
        self, symbol: str, timeframe: str, model_type: str, features: dict
    ) -> dict:
        """Predict using a single model type."""
        version = await self.model_versions_repo.get_active_version(
            model_type, symbol, timeframe
        )
        if not version:
            return {
                "status": "no_model",
                "message": f"No active {model_type} model found. Train one first.",
            }

        model = load_model(version["model_path"], version["version_id"])
        result = predict_single(
            model,
            features,
            version.get("feature_names", []),
            calibration_profile=version.get("probability_calibration"),
            prediction_target=version.get("prediction_target"),
            apply_volatility_adjustment=True,
        )
        result["model_version"] = version["version_id"]
        result["monitoring"] = self._compute_drift_alert(features, version)
        return result

    async def _predict_ensemble(
        self, symbol: str, timeframe: str, features: dict
    ) -> dict:
        """Predict using ensemble of all active models."""
        # Get all active model versions
        all_versions = await self.model_versions_repo.get_all_versions(
            symbol=symbol, limit=10,
        )
        active_versions = [v for v in all_versions if v.get("is_active") and v.get("timeframe") == timeframe]

        if not active_versions:
            return {
                "status": "no_model",
                "message": "No active models found. Train models first.",
            }

        result = ensemble_predict(active_versions, features)
        result["model_version"] = "ensemble"
        drift_checks = [self._compute_drift_alert(features, version) for version in active_versions]
        flagged = [d for d in drift_checks if d.get("drift_detected")]
        result["monitoring"] = {
            "drift_detected": len(flagged) > 0,
            "models_checked": len(drift_checks),
            "models_flagged": len(flagged),
            "details": drift_checks,
        }
        return result

    def _compute_drift_alert(self, features: dict, version: dict) -> dict:
        """Compute lightweight z-score drift signal versus training baseline."""
        profile = version.get("training_profile") or {}
        stats = profile.get("feature_stats") or {}
        threshold = profile.get("drift_threshold_zscore", 3.0)
        if not stats:
            return {
                "drift_detected": False,
                "checked_features": 0,
                "flagged_features": [],
                "reason": "missing_training_profile",
            }

        flagged_features: list[dict] = []
        checked = 0
        for feature_name, feature_stats in stats.items():
            value = features.get(feature_name)
            if value is None:
                continue
            std = feature_stats.get("std") or 0.0
            if std <= 0:
                continue
            checked += 1
            z_score = fabs((float(value) - float(feature_stats.get("mean", 0.0))) / float(std))
            if z_score >= float(threshold):
                flagged_features.append(
                    {
                        "feature": feature_name,
                        "z_score": round(z_score, 4),
                        "threshold": float(threshold),
                    }
                )

        return {
            "drift_detected": len(flagged_features) > 0,
            "checked_features": checked,
            "flagged_features": flagged_features,
        }

    # ── Queries ───────────────────────────────────────────────

    async def get_predictions(
        self, symbol: str, timeframe: str = "1h",
        model_type: str | None = None, limit: int = 50,
    ) -> list[dict]:
        return await self.predictions_repo.get_predictions(
            symbol, timeframe, model_type, limit
        )

    async def get_latest_prediction(
        self, symbol: str, timeframe: str = "1h",
        model_type: str | None = None,
    ) -> dict | None:
        return await self.predictions_repo.get_latest(symbol, timeframe, model_type)

    async def get_model_versions(
        self, model_type: str | None = None, symbol: str | None = None,
    ) -> list[dict]:
        return await self.model_versions_repo.get_all_versions(model_type, symbol)

    async def get_prediction_stats(
        self, symbol: str, timeframe: str = "1h",
    ) -> dict:
        return await self.predictions_repo.get_accuracy_stats(symbol, timeframe)
