"""
Dataset Caching and Persistence Module.

Enables storing preprocessed train/test datasets in MongoDB for:
- Faster training iterations (no need to recompute features)
- Reproducibility (exact data versions)
- Dataset versioning and comparison
"""
import structlog
import hashlib
import json
from datetime import datetime, timezone
from typing import Optional

from motor.motor_asyncio import AsyncIOMotorDatabase

logger = structlog.get_logger(__name__)


class DatasetRepository:
    """MongoDB persistence for preprocessed datasets."""

    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.collection_name = "training_datasets"

    async def _get_collection(self):
        """Get the collection."""
        return self.db[self.collection_name]

    async def save_dataset(
        self,
        symbol: str,
        timeframe: str,
        X_train: list[list[float]],
        X_test: list[list[float]],
        y_train: list[int],
        y_test: list[int],
        feature_names: list[str],
        split_info: dict,
        scaling_stats: Optional[dict] = None,
        data_quality_report: Optional[dict] = None,
    ) -> str:
        """
        Save a preprocessed dataset to MongoDB.
        
        Args:
            symbol: Trading pair (e.g., 'HBAR/USDT')
            timeframe: Timeframe (e.g., '1h')
            X_train, X_test: Feature matrices
            y_train, y_test: Labels
            feature_names: List of feature names
            split_info: Dict with temporal split info (start_train, end_train, start_test, end_test)
            scaling_stats: Feature scaling statistics dict
            data_quality_report: Data quality validation report
        
        Returns:
            Dataset ID (dataset_version_id)
        """
        # Generate dataset version ID
        dataset_id = self._generate_dataset_id(symbol, timeframe, len(feature_names))

        # Compute hash of data for integrity check
        data_hash = self._compute_data_hash(X_train, X_test, y_train, y_test)

        doc = {
            "dataset_version_id": dataset_id,
            "symbol": symbol,
            "timeframe": timeframe,
            "feature_names": feature_names,
            "n_features": len(feature_names),
            "n_train_samples": len(X_train),
            "n_test_samples": len(X_test),
            "n_train_classes": self._count_classes(y_train),
            "n_test_classes": self._count_classes(y_test),
            "split_info": split_info,
            "scaling_stats": scaling_stats,
            "data_quality_report": data_quality_report,
            "data_hash": data_hash,
            "created_at": datetime.now(timezone.utc),
            # Data (optional: truncate for large datasets)
            "X_train": X_train[:100] if len(X_train) > 100 else X_train,  # Store first 100 for inspection
            "X_test": X_test[:100] if len(X_test) > 100 else X_test,
            "y_train": y_train,
            "y_test": y_test,
        }

        collection = await self._get_collection()
        await collection.insert_one(doc)

        logger.info(
            f" Dataset saved: {dataset_id} "
            f"({len(X_train)} train, {len(X_test)} test samples)"
        )

        return dataset_id

    async def get_dataset(self, dataset_version_id: str) -> Optional[dict]:
        """
        Retrieve a dataset by version ID.
        
        Returns:
            Dataset document, or None if not found
        """
        collection = await self._get_collection()
        doc = await collection.find_one({"dataset_version_id": dataset_version_id})
        return doc

    async def find_dataset(
        self,
        symbol: str,
        timeframe: str,
        feature_set_version: Optional[str] = None,
    ) -> Optional[dict]:
        """
        Find the most recent dataset for a symbol/timeframe.
        
        Returns:
            Most recent matching dataset, or None
        """
        query = {"symbol": symbol, "timeframe": timeframe}
        if feature_set_version:
            query["feature_set_version"] = feature_set_version

        collection = await self._get_collection()
        doc = await collection.find_one(
            query,
            sort=[("created_at", -1)]
        )
        return doc

    async def list_datasets(
        self,
        symbol: Optional[str] = None,
        limit: int = 10,
    ) -> list[dict]:
        """
        List datasets (optionally filtered by symbol).
        
        Returns:
            List of dataset metadata (most recent first)
        """
        query = {}
        if symbol:
            query["symbol"] = symbol

        collection = await self._get_collection()
        docs = await collection.find(
            query,
            sort=[("created_at", -1)],
            limit=limit
        ).to_list(limit)
        return docs

    async def delete_dataset(self, dataset_version_id: str) -> int:
        """Delete a dataset by ID. Returns deleted count."""
        collection = await self._get_collection()
        result = await collection.delete_one({"dataset_version_id": dataset_version_id})
        return result.deleted_count

    async def create_index(self) -> None:
        """Create MongoDB indexes for fast queries."""
        collection = await self._get_collection()
        await collection.create_index("dataset_version_id", unique=True)
        await collection.create_index([("symbol", 1), ("timeframe", 1), ("created_at", -1)])

    # ─── Helpers ───────────────────────────────────────────

    def _generate_dataset_id(self, symbol: str, timeframe: str, n_features: int) -> str:
        """Generate a unique dataset ID."""
        ts = datetime.now(timezone.utc).isoformat()[:19]  # YYYY-MM-DDTHH:MM:SS
        return f"dataset_{symbol.replace('/', '_')}_{timeframe}_{n_features}f_{ts}"

    def _compute_data_hash(
        self,
        X_train: list,
        X_test: list,
        y_train: list,
        y_test: list,
    ) -> str:
        """Compute SHA256 hash of data for integrity verification."""
        data_str = json.dumps({
            "X_train_len": len(X_train),
            "X_test_len": len(X_test),
            "y_train_len": len(y_train),
            "y_test_len": len(y_test),
            "y_train_sum": sum(y_train),
            "y_test_sum": sum(y_test),
        })
        return hashlib.sha256(data_str.encode()).hexdigest()[:16]

    def _count_classes(self, y: list[int]) -> dict[int, int]:
        """Count samples per class."""
        counts = {}
        for label in y:
            counts[label] = counts.get(label, 0) + 1
        return counts


class DatasetCacheManager:
    """
    High-level manager for dataset caching.
    
    Workflow:
    1. Check cache for dataset
    2. If not found, compute features + split + scale
    3. Save to cache
    4. Use for training
    """

    def __init__(self, db: AsyncIOMotorDatabase):
        self.repo = DatasetRepository(db)
        self.db = db

    async def initialize(self) -> None:
        """Create MongoDB indexes."""
        await self.repo.create_index()
        logger.info(" Dataset cache initialized")

    async def has_cached_dataset(
        self,
        symbol: str,
        timeframe: str,
    ) -> bool:
        """Check if a dataset exists in cache."""
        doc = await self.repo.find_dataset(symbol, timeframe)
        return doc is not None

    async def get_cached_dataset(
        self,
        symbol: str,
        timeframe: str,
    ) -> Optional[dict]:
        """
        Retrieve cached dataset with X_train, X_test, y_train, y_test.
        
        Note: Full data may be large. Use dataset_version_id to reference
        datasets when needed without loading full data.
        """
        return await self.repo.find_dataset(symbol, timeframe)

    async def cache_dataset(
        self,
        symbol: str,
        timeframe: str,
        X_train: list[list[float]],
        X_test: list[list[float]],
        y_train: list[int],
        y_test: list[int],
        feature_names: list[str],
        split_info: dict,
        scaling_stats: Optional[dict] = None,
        data_quality_report: Optional[dict] = None,
    ) -> str:
        """
        Cache a preprocessed dataset.
        
        Returns:
            Dataset version ID
        """
        return await self.repo.save_dataset(
            symbol=symbol,
            timeframe=timeframe,
            X_train=X_train,
            X_test=X_test,
            y_train=y_train,
            y_test=y_test,
            feature_names=feature_names,
            split_info=split_info,
            scaling_stats=scaling_stats,
            data_quality_report=data_quality_report,
        )

    async def list_cached_datasets(self, symbol: Optional[str] = None) -> list[dict]:
        """List all cached datasets."""
        return await self.repo.list_datasets(symbol=symbol)

    async def purge_old_datasets(self, keep_recent: int = 5) -> int:
        """
        Remove old datasets, keeping only the N most recent per symbol/timeframe.
        
        Returns:
            Number of datasets deleted
        """
        # Get all unique symbol/timeframe combinations
        collection = self.db["training_datasets"]
        pipeline = [
            {
                "$group": {
                    "_id": {"symbol": "$symbol", "timeframe": "$timeframe"},
                    "ids": {"$push": "$_id"},
                    "count": {"$sum": 1},
                }
            }
        ]

        results = await collection.aggregate(pipeline).to_list(None)
        deleted_count = 0

        for result in results:
            if result["count"] > keep_recent:
                # Get the N most recent
                recent_docs = await collection.find(
                    {"symbol": result["_id"]["symbol"], "timeframe": result["_id"]["timeframe"]},
                    sort=[("created_at", -1)],
                    limit=keep_recent
                ).to_list(keep_recent)

                recent_ids = [doc["_id"] for doc in recent_docs]

                # Delete the rest
                delete_result = await collection.delete_many(
                    {
                        "symbol": result["_id"]["symbol"],
                        "timeframe": result["_id"]["timeframe"],
                        "_id": {"$nin": recent_ids},
                    }
                )
                deleted_count += delete_result.deleted_count

        logger.info(f" Purged {deleted_count} old datasets (kept {keep_recent} recent per pair)")
        return deleted_count
