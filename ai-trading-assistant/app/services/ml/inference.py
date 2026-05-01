"""
ML Inference Service.
Loads saved models from filesystem and runs predictions.
"""
import structlog
from collections import OrderedDict
from pathlib import Path

import joblib
import asyncio
import tempfile
from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase, AsyncIOMotorGridFSBucket

from app.services.ml.training import LABEL_MAP
from app.services.ml.feature_scaling import FeatureScaler

logger = structlog.get_logger(__name__)

# Bounded LRU model cache: {version_id: model}
_MODEL_CACHE_MAX_SIZE = 10
_model_cache: OrderedDict[str, object] = OrderedDict()


_loading_locks: dict[str, asyncio.Lock] = {}

async def load_model(db: AsyncIOMotorDatabase, gridfs_id: str | None, version_id: str, model_path: str = "") -> object:
    """
    Load a model from GridFS or filesystem, with bounded LRU caching.
    Evicts the least-recently-used model when the cache exceeds _MODEL_CACHE_MAX_SIZE.
    """
    if version_id in _model_cache:
        _model_cache.move_to_end(version_id)
        return _model_cache[version_id]

    if version_id not in _loading_locks:
        _loading_locks[version_id] = asyncio.Lock()

    async with _loading_locks[version_id]:
        # Double check after acquiring lock
        if version_id in _model_cache:
            _model_cache.move_to_end(version_id)
            return _model_cache[version_id]

        if gridfs_id:
            bucket = AsyncIOMotorGridFSBucket(db)
            tmp_name = None
            try:
                # We use delete=False to avoid Windows PermissionError if joblib opens it again
                with tempfile.NamedTemporaryFile(suffix='.joblib', delete=False) as tmp:
                    tmp_name = tmp.name
                    grid_stream = await bucket.open_download_stream(ObjectId(gridfs_id))
                    bytes_data = await grid_stream.read()
                    tmp.write(bytes_data)
                    tmp.flush()

                # Load model
                model = joblib.load(tmp_name)
            finally:
                # Always cleanup the temp file
                if tmp_name:
                    Path(tmp_name).unlink(missing_ok=True)
        else:
            # Fallback for legacy models stored locally
            path = Path(model_path)
            if not path.exists():
                raise FileNotFoundError(f"Model file not found locally: {model_path}")
            model = joblib.load(path)

        _model_cache[version_id] = model
        _model_cache.move_to_end(version_id)

        # Evict oldest entries if cache exceeds max size
        while len(_model_cache) > _MODEL_CACHE_MAX_SIZE:
            evicted_key, _ = _model_cache.popitem(last=False)
            logger.info(" Evicted model %s from cache (LRU)", evicted_key)
            _loading_locks.pop(evicted_key, None)

        logger.info(" Loaded model %s (cache size: %d)", version_id, len(_model_cache))
        return model


def _reconstruct_scaler(scaling_stats: dict | None) -> FeatureScaler | None:
    """
    Reconstruct a FeatureScaler from the stored scaling_stats metadata.
    Returns None if no scaling stats are available (legacy model).
    """
    if not scaling_stats:
        return None

    stats = scaling_stats.get("statistics")
    method = scaling_stats.get("method", "standard")
    if not stats or not isinstance(stats, dict):
        return None

    scaler = FeatureScaler(method=method)
    scaler.statistics = stats
    scaler.is_fitted = True
    return scaler


def predict_single(
    model,
    features: dict[str, float | None],
    feature_names: list[str],
    scaling_stats: dict | None = None,
) -> dict:
    """
    Run a single prediction using a loaded model.

    If scaling_stats is provided (from model_version document),
    features are scaled to match the training distribution.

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

    # Apply feature scaling if scaler stats are available
    scaler = _reconstruct_scaler(scaling_stats)
    if scaler is not None:
        try:
            row = scaler.transform([row], feature_names, handle_missing="mean")[0]
        except Exception as exc:
            logger.warning("Could not apply feature scaling at inference: %s", exc)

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
    logger.info(" Model cache cleared: %s", version_id or "all")
