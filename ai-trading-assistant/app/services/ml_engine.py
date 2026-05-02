"""
ML Engine Orchestrator Service.
Bridges the training pipeline, inference, and ensemble with MongoDB repositories.
"""
import structlog
from math import fabs
from datetime import datetime, timezone

from motor.motor_asyncio import AsyncIOMotorDatabase, AsyncIOMotorGridFSBucket
from pathlib import Path

from app.repositories.features_repo import FeaturesRepository
from app.repositories.predictions_repo import PredictionsRepository
from app.repositories.model_versions_repo import ModelVersionsRepository
from app.repositories.market_data_repo import MarketDataRepository
from app.services.ml.training import run_training_pipeline
from app.services.ml.inference import load_model, predict_single, clear_cache
from app.services.ml.ensemble import ensemble_predict
from app.services.ml_governance import MLGovernanceService
from app.config import settings

logger = structlog.get_logger(__name__)


class MLEngineService:
    """Orchestrates model training, inference, and prediction storage."""

    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.features_repo = FeaturesRepository(db)
        self.predictions_repo = PredictionsRepository(db)
        self.model_versions_repo = ModelVersionsRepository(db)
        self.market_data_repo = MarketDataRepository(db)
        self.ml_governance = MLGovernanceService(db)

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
        )

        # Save model metadata to MongoDB
        bucket = AsyncIOMotorGridFSBucket(self.db)
        saved_versions = []
        for result in results:
            # Deactivate previous versions of this model type
            await self.model_versions_repo.deactivate_previous(
                result["model_type"], symbol, timeframe,
            )

            local_path = Path(result["model_path"])
            grid_id = None
            
            try:
                with open(local_path, "rb") as f:
                    file_data = f.read()
                    
                grid_id = await bucket.upload_from_stream(
                    f"{result['version_id']}.joblib",
                    file_data
                )

                version_doc = {
                    "version_id": result["version_id"],
                    "gridfs_id": str(grid_id),
                    "model_type": result["model_type"],
                    "symbol": symbol,
                    "timeframe": timeframe,
                    "accuracy": result["accuracy"],
                    "f1_score": result["f1_score"],
                    "precision": result["precision"],
                    "recall": result["recall"],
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
                    "training_profile": result.get("training_profile", {}),
                    "model_path": result["model_path"],
                    "is_active": True,
                    "is_pinned": False,
                    "created_at": datetime.now(timezone.utc),
                }
                await self.model_versions_repo.save_version(version_doc)
                saved_versions.append(version_doc)

                # Delete local file only on complete success
                local_path.unlink(missing_ok=True)
                
                # Clear cached model if it was previously loaded
                clear_cache(result["version_id"])
                
            except Exception as exc:
                logger.error("Failed to upload/save model %s: %s", result["version_id"], exc)
                if grid_id is not None:
                    try:
                        await bucket.delete(grid_id)
                    except Exception as cleanup_exc:
                        logger.error("Failed to cleanup GridFS chunk %s: %s", grid_id, cleanup_exc)
                raise exc

        run_id = await self.ml_governance.persist_training_audit(
            symbol=symbol,
            timeframe=timeframe,
            model_types=model_types,
            lookback=lookback,
            threshold=threshold,
            feature_docs=feature_docs,
            training_results=results,
        )

        return {
            "status": "completed",
            "symbol": symbol,
            "timeframe": timeframe,
            "run_id": run_id,
            "models_trained": len(saved_versions),
            "results": [
                {
                    "version_id": v["version_id"],
                    "model_type": v["model_type"],
                    "accuracy": v["accuracy"],
                    "f1_score": v["f1_score"],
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
        if settings.ml_model_pinning_enforced and (not version or not version.get("is_pinned")):
            if not settings.ml_allow_unpinned_fallback:
                return {
                    "status": "no_model",
                    "message": f"No pinned {model_type} model is active for {symbol} {timeframe}.",
                }
        if not version:
            return {
                "status": "no_model",
                "message": f"No active {model_type} model found. Train one first.",
            }

        # Pass db and gridfs_id to load_model
        model = await load_model(self.db, version.get("gridfs_id"), version["version_id"])
        result = predict_single(
            model, features, version.get("feature_names", []),
            scaling_stats=version.get("scaling_stats"),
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
            symbol=symbol, limit=10
        )
        active_versions = [v for v in all_versions if v.get("is_active") and v.get("timeframe") == timeframe]

        if not active_versions:
            return {
                "status": "no_model",
                "message": "No active models found. Train models first.",
            }

        result = await ensemble_predict(self.db, active_versions, features)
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

    async def pin_model_version(self, *, version_id: str) -> dict:
        version = await self.model_versions_repo.get_version_by_id(version_id)
        if not version:
            return {"status": "not_found", "version_id": version_id}
        ok = await self.model_versions_repo.pin_version(
            version_id=version_id,
            model_type=str(version["model_type"]),
            symbol=str(version["symbol"]),
            timeframe=str(version["timeframe"]),
        )
        return {"status": "pinned" if ok else "not_modified", "version_id": version_id}

    async def rollback_model_version(self, *, version_id: str) -> dict:
        version = await self.model_versions_repo.get_version_by_id(version_id)
        if not version:
            return {"status": "not_found", "version_id": version_id}
        ok = await self.model_versions_repo.rollback_to_version(
            version_id=version_id,
            model_type=str(version["model_type"]),
            symbol=str(version["symbol"]),
            timeframe=str(version["timeframe"]),
        )
        return {"status": "rolled_back" if ok else "not_modified", "version_id": version_id}

    async def evaluate_prediction_accuracy(self, horizon: int = 1, limit: int = 100) -> dict:
        """
        Evaluate past un-evaluated predictions against actual market outcomes (F-05).
        Groups by symbol/timeframe to minimize lookups.
        """
        from app.config import settings
        
        if not getattr(settings, "prediction_accuracy_tracking_enabled", True):
            return {"status": "disabled"}
            
        horizon = getattr(settings, "prediction_accuracy_tracking_horizon", horizon)
            
        # Get oldest unevaluated predictions first
        query = {"evaluated": {"$ne": True}}
        predictions = await self.predictions_repo.find_many(query, sort=[("timestamp", 1)], limit=limit)
        
        if not predictions:
            return {"status": "no_unevaluated_predictions"}
            
        evaluated_count = 0
        correct_count = 0
        
        for pred in predictions:
            symbol = pred.get("symbol")
            timeframe = pred.get("timeframe")
            pred_time = pred.get("timestamp")
            
            if not symbol or not timeframe or not pred_time:
                continue
                
            # Fetch subsequent candles to check outcome
            candles = await self.market_data_repo.get_candles(
                symbol, timeframe, start=pred_time, limit=horizon + 5
            )
            
            if not candles or len(candles) <= horizon:
                continue
                
            candles = sorted(candles, key=lambda x: x.get("timestamp", ""))
            
            entry_price = float(candles[0].get("close", 0) or 0)
            exit_price = float(candles[horizon].get("close", 0) or 0)
            
            if entry_price <= 0 or exit_price <= 0:
                continue
                
            percent_return = (exit_price - entry_price) / entry_price
            prediction_label = pred.get("prediction")
            is_correct = False
            
            if prediction_label == "bullish" and percent_return > 0:
                is_correct = True
            elif prediction_label == "bearish" and percent_return < 0:
                is_correct = True
            elif prediction_label == "neutral" and abs(percent_return) < 0.001:
                is_correct = True
                
            update_data = {
                "evaluated": True,
                "actual_return_pct": round(percent_return * 100, 4),
                "is_correct": is_correct,
                "evaluated_at": datetime.now(timezone.utc)
            }
            
            if hasattr(self.predictions_repo, "update_one"):
                await self.predictions_repo.update_one({"_id": pred["_id"]}, {"$set": update_data})
                evaluated_count += 1
                if is_correct:
                    correct_count += 1
                
        return {
            "status": "completed",
            "evaluated": evaluated_count,
            "correct": correct_count,
            "accuracy": round(correct_count / evaluated_count, 4) if evaluated_count > 0 else 0.0
        }
