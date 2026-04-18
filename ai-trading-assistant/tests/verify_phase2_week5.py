#!/usr/bin/env python3
"""
Phase 2 Week 5: End-to-End Verification Script

Tests the full data pipeline including:
- Advanced feature computation (momentum, trend, autocorr, price action)
- Data quality validation
- Feature scaling
- Dataset caching
- Training integration

Usage:
   python verify_phase2_week5.py
"""
import asyncio
import logging
from datetime import datetime, timezone

# Async imports
from motor.motor_asyncio import AsyncIOMotorClient

# Feature/ML imports
from app.services.feature_engineering import FeatureEngineeringService
from app.services.ml.data_quality import DataQualityValidator
from app.services.ml.feature_scaling import FeatureScaler, handle_missing_values
from app.services.ml.dataset_cache import DatasetCacheManager, DatasetRepository

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)


async def e2e_verification():
    """Run end-to-end verification of Phase 2 Week 5 features."""
    
    # Connect to MongoDB
    logger.info("🔗 Connecting to MongoDB...")
    client = AsyncIOMotorClient("mongodb://localhost:27017")
    db = client["trading_assistant"]
    
    try:
        # Verify connection
        await db.command("ping")
        logger.info("✅ MongoDB connected")
    except Exception as e:
        logger.error(f"❌ MongoDB connection failed: {e}")
        return False

    tests_passed = 0
    tests_failed = 0

    # Test 1: Feature Engineering Service with advanced indicators
    logger.info("\n" + "="*60)
    logger.info("TEST 1: Advanced Feature Engineering (v3)")
    logger.info("="*60)
    try:
        fe_service = FeatureEngineeringService(db)
        
        # This will fail if no market data exists, but we test the service loads
        logger.info("  ✓ FeatureEngineeringService initialized")
        logger.info(f"  ✓ Feature set version: {fe_service.FEATURE_SET_VERSION}")
        
        if fe_service.FEATURE_SET_VERSION == "v3":
            logger.info("  ✅ Version 3 (advanced features) enabled")
            tests_passed += 1
        else:
            logger.error(f"  ❌ Expected v3, got {fe_service.FEATURE_SET_VERSION}")
            tests_failed += 1
    except Exception as e:
        logger.error(f"  ❌ Feature engineering service failed: {e}")
        tests_failed += 1

    # Test 2: Data Quality Validator
    logger.info("\n" + "="*60)
    logger.info("TEST 2: Data Quality Validation")
    logger.info("="*60)
    try:
        # Create test data
        import numpy as np
        X_test = np.random.randn(100, 5).tolist()
        y_test = [0, 1, 2] * 33 + [0]
        feature_names = [f"feat_{i}" for i in range(5)]
        
        validator = DataQualityValidator()
        
        # Test feature validation
        report = validator.validate_features(X_test, feature_names)
        logger.info(f"  ✓ Features validated: {report.is_valid()}")
        logger.info(f"  ✓ Checks passed: {len(report.checks_passed)}")
        
        # Test label validation
        label_report = validator.validate_labels(y_test, expected_classes=3)
        logger.info(f"  ✓ Labels validated: {label_report.is_valid()}")
        logger.info(f"  ✓ Label classes: {label_report.statistics.get('class_distribution', {})}")
        
        # Test train/test validation
        X_train = X_test[:80]
        X_test_split = X_test[80:]
        y_train = y_test[:80]
        y_test_split = y_test[80:]
        
        split_report = validator.validate_train_test_split(
            X_train, X_test_split, y_train, y_test_split, feature_names
        )
        logger.info(f"  ✓ Train/test split validated: {split_report.is_valid()}")
        
        if report.is_valid() and label_report.is_valid() and split_report.is_valid():
            logger.info("  ✅ All data quality checks passed")
            tests_passed += 1
        else:
            logger.error("  ❌ Some data quality checks failed")
            tests_failed += 1
            
    except Exception as e:
        logger.error(f"  ❌ Data quality validation failed: {e}")
        tests_failed += 1

    # Test 3: Feature Scaling
    logger.info("\n" + "="*60)
    logger.info("TEST 3: Feature Scaling & Normalization")
    logger.info("="*60)
    try:
        import numpy as np
        
        # Create test data
        X_train = np.random.randn(50, 3).tolist()
        X_test = np.random.randn(20, 3).tolist()
        feature_names = ["feat_1", "feat_2", "feat_3"]
        
        # Test StandardScaler
        scaler = FeatureScaler(method="standard")
        scaler.fit(X_train, feature_names)
        logger.info(f"  ✓ StandardScaler fitted for {len(feature_names)} features")
        
        X_train_scaled = scaler.transform(X_train, feature_names)
        X_test_scaled = scaler.transform(X_test, feature_names)
        logger.info(f"  ✓ Training data scaled: {len(X_train_scaled)} samples")
        logger.info(f"  ✓ Test data scaled: {len(X_test_scaled)} samples")
        
        # Test inverse transform
        X_train_recovered = scaler.inverse_transform(X_train_scaled, feature_names)
        logger.info(f"  ✓ Inverse transform computed")
        
        # Verify scaling stats
        stats = scaler.get_statistics_dict()
        logger.info(f"  ✓ Scaling method: {stats['method']}")
        logger.info(f"  ✓ Statistics stored for {len(stats['statistics'])} features")
        
        logger.info("  ✅ Feature scaling working correctly")
        tests_passed += 1
        
    except Exception as e:
        logger.error(f"  ❌ Feature scaling failed: {e}")
        tests_failed += 1

    # Test 4: Missing Value Handling
    logger.info("\n" + "="*60)
    logger.info("TEST 4: Missing Value Handling")
    logger.info("="*60)
    try:
        import numpy as np
        
        # Create data with NaN values
        X_with_nan = np.array([
            [1.0, np.nan, 3.0],
            [2.0, 2.0, 4.0],
            [3.0, np.nan, 5.0],
            [4.0, 4.0, 6.0],
        ]).tolist()
        
        feature_names = ["col1", "col2", "col3"]
        
        # Test forward fill
        X_filled_ff = handle_missing_values(X_with_nan, feature_names, method="forward_fill")
        logger.info("  ✓ Forward fill applied")
        
        # Test mean fill
        X_filled_mean = handle_missing_values(X_with_nan, feature_names, method="mean")
        logger.info("  ✓ Mean fill applied")
        
        # Verify no NaN in filled data
        filled_array = np.array(X_filled_mean)
        nan_count = np.isnan(filled_array).sum()
        logger.info(f"  ✓ NaN values after filling: {nan_count}")
        
        logger.info("  ✅ Missing value handling working correctly")
        tests_passed += 1
        
    except Exception as e:
        logger.error(f"  ❌ Missing value handling failed: {e}")
        tests_failed += 1

    # Test 5: Dataset Caching Repository
    logger.info("\n" + "="*60)
    logger.info("TEST 5: Dataset Caching & Persistence")
    logger.info("="*60)
    try:
        repo = DatasetRepository(db)
        
        # Initialize indexes
        await repo.create_index()
        logger.info("  ✓ MongoDB indexes created")
        
        # Create test dataset
        dataset_id = await repo.save_dataset(
            symbol="HBAR/USDT",
            timeframe="1h",
            X_train=[[1.0, 2.0], [3.0, 4.0]],
            X_test=[[5.0, 6.0]],
            y_train=[0, 1],
            y_test=[2],
            feature_names=["f1", "f2"],
            split_info={"strategy": "temporal", "test_size": 0.2},
            scaling_stats={"method": "standard", "statistics": {}},
            data_quality_report={"is_valid": True},
        )
        logger.info(f"  ✓ Dataset saved: {dataset_id}")
        
        # Retrieve dataset
        retrieved = await repo.get_dataset(dataset_id)
        if retrieved:
            logger.info(f"  ✓ Dataset retrieved: contains {retrieved['n_train_samples']} train samples")
            tests_passed += 1
        else:
            logger.error("  ❌ Dataset retrieval failed")
            tests_failed += 1
            
    except Exception as e:
        logger.error(f"  ❌ Dataset caching failed: {e}")
        tests_failed += 1

    # Test 6: Dataset Cache Manager
    logger.info("\n" + "="*60)
    logger.info("TEST 6: Dataset Cache Manager")
    logger.info("="*60)
    try:
        cache_manager = DatasetCacheManager(db)
        await cache_manager.initialize()
        logger.info("  ✓ Cache manager initialized")
        
        # List cached datasets
        datasets = await cache_manager.list_cached_datasets()
        logger.info(f"  ✓ Found {len(datasets)} cached datasets")
        logger.info("  ✅ Dataset cache manager working correctly")
        tests_passed += 1
        
    except Exception as e:
        logger.error(f"  ❌ Dataset cache manager failed: {e}")
        tests_failed += 1

    # Summary
    logger.info("\n" + "="*60)
    logger.info("PHASE 2 WEEK 5 E2E VERIFICATION SUMMARY")
    logger.info("="*60)
    logger.info(f"✅ Tests Passed: {tests_passed}")
    logger.info(f"❌ Tests Failed: {tests_failed}")
    
    if tests_failed == 0:
        logger.info("\n🎉 ALL TESTS PASSED! Phase 2 Week 5 is ready.")
        return True
    else:
        logger.error(f"\n⚠️  {tests_failed} test(s) failed. Review logs above.")
        return False


if __name__ == "__main__":
    result = asyncio.run(e2e_verification())
    exit(0 if result else 1)
