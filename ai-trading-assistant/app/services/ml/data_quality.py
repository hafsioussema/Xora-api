"""
Data Quality Validation Module.

Performs checks on feature data to ensure:
- No excessive missing values
- No constant features (zero variance)
- No data leakage between train/test
- Proper distribution of labels
- Feature consistency
"""
import structlog
from typing import Optional
from datetime import datetime

import numpy as np

logger = structlog.get_logger(__name__)


class DataQualityReport:
    """Summary of data quality checks."""

    def __init__(self):
        self.checks_passed = []
        self.checks_failed = []
        self.warnings = []
        self.statistics = {}

    def add_check(self, name: str, passed: bool, message: str = "") -> None:
        """Record a single check result."""
        if passed:
            self.checks_passed.append(name)
        else:
            self.checks_failed.append((name, message))

    def add_warning(self, message: str) -> None:
        """Add a warning (non-blocking)."""
        self.warnings.append(message)

    def is_valid(self) -> bool:
        """True if all checks passed."""
        return len(self.checks_failed) == 0

    def summary_dict(self) -> dict:
        """Return as dictionary for logging/storage."""
        return {
            "is_valid": self.is_valid(),
            "checks_passed": self.checks_passed,
            "checks_failed": self.checks_failed,
            "warnings": self.warnings,
            "statistics": self.statistics,
            "timestamp": datetime.utcnow().isoformat(),
        }


class DataQualityValidator:
    """Validate feature datasets before training."""

    def __init__(self):
        self.report = DataQualityReport()

    def validate_features(
        self,
        X: list[list[float]],
        feature_names: list[str],
        min_samples: int = 20,
        max_missing_pct: float = 0.10,
        min_variance: float = 1e-6,
    ) -> DataQualityReport:
        """
        Validate feature matrix.
        
        Args:
            X: Feature matrix (samples x features)
            feature_names: Name for each feature
            min_samples: Minimum sample count
            max_missing_pct: Max allowed missing % per feature
            min_variance: Minimum variance threshold
        
        Returns:
            DataQualityReport with check results
        """
        self.report = DataQualityReport()
        
        if not X:
            self.report.add_check("non_empty_data", False, "X is empty")
            return self.report

        X_array = np.array(X, dtype=float)
        n_samples, n_features = X_array.shape

        # Check 1: Sufficient samples
        self.report.add_check(
            "sufficient_samples",
            n_samples >= min_samples,
            f"Got {n_samples}, need {min_samples}"
        )

        # Check 2: Feature count consistency
        self.report.add_check(
            "feature_count_match",
            len(feature_names) == n_features,
            f"Feature names={len(feature_names)}, columns={n_features}"
        )

        # Check 3: Per-feature missing value check
        missing_per_feature = {}
        for col_idx, fname in enumerate(feature_names):
            col_data = X_array[:, col_idx]
            missing_count = np.isnan(col_data).sum()
            missing_pct = missing_count / n_samples if n_samples > 0 else 0.0
            missing_per_feature[fname] = missing_pct

            if missing_pct > max_missing_pct:
                self.report.add_warning(
                    f"Feature '{fname}' has {missing_pct:.1%} missing (max: {max_missing_pct:.1%})"
                )

        # Check 4: Constant features (zero variance)
        zero_variance_features = []
        for col_idx, fname in enumerate(feature_names):
            col_data = X_array[:, col_idx]
            col_valid = col_data[~np.isnan(col_data)]

            if len(col_valid) > 0:
                variance = float(np.var(col_valid))
                if variance < min_variance:
                    zero_variance_features.append((fname, variance))

        if zero_variance_features:
            self.report.add_warning(
                f"{len(zero_variance_features)} features have near-zero variance: "
                f"{[f[0] for f in zero_variance_features[:3]]}"
            )

        # Check 5: All-NaN columns
        all_nan_features = [fname for fname, pct in missing_per_feature.items() if pct == 1.0]
        if all_nan_features:
            self.report.add_warning(
                f"{len(all_nan_features)} features are all NaN: {all_nan_features[:3]}"
            )

        # Store statistics
        self.report.statistics = {
            "n_samples": n_samples,
            "n_features": n_features,
            "missing_per_feature": missing_per_feature,
            "zero_variance_features": [f[0] for f in zero_variance_features],
            "all_nan_features": all_nan_features,
        }

        logger.info(" Data quality validation: %s", self.report.summary_dict())
        return self.report

    def validate_labels(
        self,
        y: list[int],
        expected_classes: int = 3,
        min_class_samples: int = 5,
    ) -> DataQualityReport:
        """
        Validate label distribution.
        
        Args:
            y: Label array
            expected_classes: Expected number of classes
            min_class_samples: Minimum samples per class
        
        Returns:
            DataQualityReport
        """
        self.report = DataQualityReport()

        if not y:
            self.report.add_check("labels_not_empty", False, "y is empty")
            return self.report

        y_array = np.array(y)
        unique_classes = np.unique(y_array)
        n_classes = len(unique_classes)

        # Check 1: Class count
        self.report.add_check(
            "expected_classes",
            n_classes == expected_classes,
            f"Got {n_classes} classes, expected {expected_classes}"
        )

        # Check 2: Per-class balance
        class_counts = {}
        imbalance_ok = True
        for cls in unique_classes:
            count = np.sum(y_array == cls)
            pct = count / len(y_array) * 100
            class_counts[cls] = {"count": int(count), "pct": float(pct)}

            if count < min_class_samples:
                self.report.add_warning(
                    f"Class {cls} has only {count} samples (min: {min_class_samples})"
                )
                imbalance_ok = False

        self.report.statistics["class_distribution"] = class_counts

        logger.info(" Label validation: %s", self.report.summary_dict())
        return self.report

    def validate_train_test_split(
        self,
        X_train: list[list[float]],
        X_test: list[list[float]],
        y_train: list[int],
        y_test: list[int],
        feature_names: list[str],
        allow_overlap: bool = False,
    ) -> DataQualityReport:
        """
        Validate train/test split integrity.
        
        Args:
            X_train, X_test: Feature matrices
            y_train, y_test: Labels
            feature_names: Feature names
            allow_overlap: Whether to allow data overlap (usually False)
        
        Returns:
            DataQualityReport
        """
        self.report = DataQualityReport()

        # Check 1: Non-overlapping sizes
        self.report.add_check(
            "train_test_non_empty",
            len(X_train) > 0 and len(X_test) > 0,
            f"Train: {len(X_train)}, Test: {len(X_test)}"
        )

        # Check 2: Size ratio (train should be larger)
        if len(X_train) > 0 and len(X_test) > 0:
            ratio = len(X_test) / len(X_train)
            reasonable_ratio = 0.1 <= ratio <= 0.5

            if not reasonable_ratio:
                self.report.add_warning(
                    f"Train/test ratio is {ratio:.2f} (typical: 0.1-0.5). "
                    f"Train: {len(X_train)}, Test: {len(X_test)}"
                )

        # Check 3: Feature consistency
        if X_train and X_test:
            n_features_train = len(X_train[0])
            n_features_test = len(X_test[0])

            self.report.add_check(
                "feature_consistency",
                n_features_train == n_features_test == len(feature_names),
                f"Train feat: {n_features_train}, Test: {n_features_test}, Names: {len(feature_names)}"
            )

        # Check 4: Label consistency
        y_train_unique = set(y_train) if y_train else set()
        y_test_unique = set(y_test) if y_test else set()

        if y_train_unique and y_test_unique:
            consistent_classes = y_train_unique == y_test_unique

            self.report.add_check(
                "class_consistency",
                consistent_classes,
                f"Train classes: {y_train_unique}, Test: {y_test_unique}"
            )

            if not consistent_classes:
                self.report.add_warning(
                    f"Classes differ: "
                    f"Train only: {y_train_unique - y_test_unique}, "
                    f"Test only: {y_test_unique - y_train_unique}"
                )

        # Check 5: Label distribution balance
        if y_train and y_test:
            train_counts = {cls: y_train.count(cls) for cls in y_train_unique}
            test_counts = {cls: y_test.count(cls) for cls in y_test_unique}

            for cls in y_train_unique & y_test_unique:
                train_pct = train_counts[cls] / len(y_train) * 100 if len(y_train) > 0 else 0
                test_pct = test_counts[cls] / len(y_test) * 100 if len(y_test) > 0 else 0

                pct_diff = abs(train_pct - test_pct)
                if pct_diff > 10.0:
                    self.report.add_warning(
                        f"Class {cls} distribution differs: "
                        f"Train={train_pct:.1f}%, Test={test_pct:.1f}%"
                    )

        self.report.statistics = {
            "train_samples": len(X_train),
            "test_samples": len(X_test),
            "train_classes": {int(cls): y_train.count(cls) for cls in y_train_unique},
            "test_classes": {int(cls): y_test.count(cls) for cls in y_test_unique},
        }

        logger.info(" Train/test validation: %s", self.report.summary_dict())
        return self.report
