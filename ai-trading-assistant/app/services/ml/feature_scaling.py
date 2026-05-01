"""
Feature Scaling and Normalization Module.

Handles:
- StandardScaler (z-score normalization)
- RobustScaler (outlier-resistant scaling)
- Missing value imputation
- Outlier winsorization
- Scaling metadata for reproducibility
"""
import structlog
import math
from typing import Optional

import numpy as np

logger = structlog.get_logger(__name__)


class FeatureScaler:
    """
    Fit-transform-inverse pattern for feature scaling.
    Stores statistics (mean, std, min, max) for reproducible scaling.
    """

    def __init__(self, method: str = "standard"):
        """
        Args:
            method: 'standard' (z-score) or 'robust' (outlier-resistant)
        """
        self.method = method
        self.statistics = {}  # { feature_name: {mean, std, q25, q75, ...} }
        self.is_fitted = False

    def fit(self, X: list[list[float]], feature_names: list[str]) -> None:
        """
        Compute and store scaling statistics from training data.
        
        Args:
            X: List of feature vectors (samples x features)
            feature_names: List of feature names (length == len(X[0]))
        """
        if not X or not feature_names:
            logger.warning("Cannot fit scaler: empty data or feature names")
            return

        n_features = len(feature_names)
        if n_features != len(X[0]):
            raise ValueError(f"Feature names count ({n_features}) != data columns ({len(X[0])})")

        # Transpose to get features as rows
        X_array = np.array(X)
        
        for col_idx, feature_name in enumerate(feature_names):
            col_data = X_array[:, col_idx]
            
            # Remove NaN for statistics
            col_data_valid = col_data[~np.isnan(col_data)]
            
            if len(col_data_valid) == 0:
                # All NaN column — skip
                self.statistics[feature_name] = {
                    "method": self.method,
                    "count": 0,
                    "mean": None,
                    "std": None,
                    "min": None,
                    "max": None,
                    "q25": None,
                    "q75": None,
                    "median": None,
                }
                continue

            if self.method == "standard":
                stats = {
                    "method": "standard",
                    "count": len(col_data_valid),
                    "mean": float(np.mean(col_data_valid)),
                    "std": float(np.std(col_data_valid, ddof=1)) if len(col_data_valid) > 1 else 0.0,
                    "min": float(np.min(col_data_valid)),
                    "max": float(np.max(col_data_valid)),
                    "median": float(np.median(col_data_valid)),
                }
            elif self.method == "robust":
                q25 = float(np.percentile(col_data_valid, 25))
                q75 = float(np.percentile(col_data_valid, 75))
                iqr = q75 - q25
                
                stats = {
                    "method": "robust",
                    "count": len(col_data_valid),
                    "mean": float(np.mean(col_data_valid)),
                    "q25": q25,
                    "q75": q75,
                    "iqr": iqr,
                    "median": float(np.median(col_data_valid)),
                    "min": float(np.min(col_data_valid)),
                    "max": float(np.max(col_data_valid)),
                }
            else:
                raise ValueError(f"Unknown scaling method: {self.method}")

            self.statistics[feature_name] = stats

        self.is_fitted = True
        logger.info(" Scaler fitted for %d features using %s method", n_features, self.method)

    def transform(
        self,
        X: list[list[float]],
        feature_names: list[str],
        handle_missing: str = "mean",
    ) -> list[list[float]]:
        """
        Apply scaling transformation to data.
        
        Args:
            X: List of feature vectors
            feature_names: Feature names (must match fit order)
            handle_missing: 'mean', 'median', 'zero', or 'skip'
        
        Returns:
            Scaled feature vectors
        """
        if not self.is_fitted:
            raise ValueError("Scaler not fitted. Call fit() first.")

        if len(feature_names) != len(X[0] if X else []):
            raise ValueError("Feature names count != data columns")

        X_array = np.array(X, dtype=float)
        X_scaled = np.copy(X_array)

        for col_idx, feature_name in enumerate(feature_names):
            if feature_name not in self.statistics:
                logger.warning(f"Feature {feature_name} not in scaler statistics. Skipping.")
                continue

            stats = self.statistics[feature_name]
            col_data = X_array[:, col_idx]

            # Handle missing values
            nan_mask = np.isnan(col_data)
            if np.any(nan_mask):
                if handle_missing == "mean":
                    fill_val = stats.get("mean")
                elif handle_missing == "median":
                    fill_val = stats.get("median")
                elif handle_missing == "zero":
                    fill_val = 0.0
                elif handle_missing == "skip":
                    # Keep NaN as is (will be handled later)
                    continue
                else:
                    fill_val = 0.0

                if fill_val is not None:
                    col_data = np.where(nan_mask, fill_val, col_data)

            # Apply scaling
            if self.method == "standard":
                mean = stats.get("mean", 0.0)
                std = stats.get("std", 1.0)
                if std == 0 or std is None:
                    std = 1.0
                X_scaled[:, col_idx] = (col_data - mean) / std

            elif self.method == "robust":
                median = stats.get("median", 0.0)
                iqr = stats.get("iqr", 1.0)
                if iqr == 0 or iqr is None:
                    iqr = 1.0
                X_scaled[:, col_idx] = (col_data - median) / iqr

        return X_scaled.tolist()

    def inverse_transform(
        self,
        X_scaled: list[list[float]],
        feature_names: list[str],
    ) -> list[list[float]]:
        """
        Reverse the scaling transformation.
        
        Args:
            X_scaled: Scaled feature vectors
            feature_names: Feature names
        
        Returns:
            Original-scale feature vectors
        """
        if not self.is_fitted:
            raise ValueError("Scaler not fitted.")

        X_array = np.array(X_scaled, dtype=float)
        X_original = np.copy(X_array)

        for col_idx, feature_name in enumerate(feature_names):
            if feature_name not in self.statistics:
                continue

            stats = self.statistics[feature_name]
            col_data = X_array[:, col_idx]

            if self.method == "standard":
                mean = stats.get("mean", 0.0)
                std = stats.get("std", 1.0)
                if std == 0 or std is None:
                    std = 1.0
                X_original[:, col_idx] = col_data * std + mean

            elif self.method == "robust":
                median = stats.get("median", 0.0)
                iqr = stats.get("iqr", 1.0)
                if iqr == 0 or iqr is None:
                    iqr = 1.0
                X_original[:, col_idx] = col_data * iqr + median

        return X_original.tolist()

    def get_statistics_dict(self) -> dict:
        """Return scaling statistics for serialization / logging."""
        return {
            "method": self.method,
            "is_fitted": self.is_fitted,
            "statistics": self.statistics,
        }


def handle_outliers(
    X: list[list[float]],
    feature_names: list[str],
    method: str = "winsorize",
    quantile: float = 0.95,
) -> list[list[float]]:
    """
    Detect and handle outliers in feature data.
    
    Args:
        X: List of feature vectors
        feature_names: Feature names
        method: 'winsorize' (clip to quantile) or 'remove' (drop rows)
        quantile: Quantile threshold (0.95 = clip at 5th and 95th percentile)
    
    Returns:
        Cleaned feature vectors (or original if using 'remove')
    """
    X_array = np.array(X, dtype=float)
    X_clean = np.copy(X_array)

    lower_q = 1.0 - quantile
    upper_q = quantile

    for col_idx, feature_name in enumerate(feature_names):
        col_data = X_array[:, col_idx]
        col_valid = col_data[~np.isnan(col_data)]

        if len(col_valid) == 0:
            continue

        lower_bound = np.percentile(col_valid, lower_q * 100)
        upper_bound = np.percentile(col_valid, upper_q * 100)

        if method == "winsorize":
            # Clip values to quantile bounds
            X_clean[:, col_idx] = np.clip(col_data, lower_bound, upper_bound)

    return X_clean.tolist()


def handle_missing_values(
    X: list[list[float]],
    feature_names: list[str],
    method: str = "forward_fill",
) -> list[list[float]]:
    """
    Handle missing (NaN) values in features.
    
    Args:
        X: List of feature vectors
        feature_names: Feature names
        method: 'forward_fill', 'mean', 'zero', 'interpolate'
    
    Returns:
        Data with missing values handled
    """
    X_array = np.array(X, dtype=float)
    X_clean = np.copy(X_array)

    for col_idx, feature_name in enumerate(feature_names):
        col_data = X_clean[:, col_idx]
        nan_mask = np.isnan(col_data)

        if not np.any(nan_mask):
            continue

        if method == "forward_fill":
            # Forward fill: use last valid value
            for i in range(len(col_data)):
                if np.isnan(col_data[i]):
                    if i > 0 and not np.isnan(col_data[i - 1]):
                        col_data[i] = col_data[i - 1]

        elif method == "mean":
            # Fill with column mean
            col_valid = col_data[~nan_mask]
            if len(col_valid) > 0:
                mean_val = np.mean(col_valid)
                col_data[nan_mask] = mean_val

        elif method == "zero":
            col_data[nan_mask] = 0.0

        elif method == "interpolate":
            # Linear interpolation
            valid_indices = np.where(~nan_mask)[0]
            if len(valid_indices) > 1:
                for i in range(len(col_data)):
                    if np.isnan(col_data[i]):
                        # Find closest valid values
                        before = valid_indices[valid_indices < i]
                        after = valid_indices[valid_indices > i]

                        if len(before) > 0 and len(after) > 0:
                            i_before = int(before[-1])
                            i_after = int(after[0])
                            val_before = col_data[i_before]
                            val_after = col_data[i_after]

                            # Linear interpolation
                            frac = (i - i_before) / (i_after - i_before)
                            col_data[i] = val_before + frac * (val_after - val_before)
                        elif len(before) > 0:
                            col_data[i] = col_data[int(before[-1])]
                        elif len(after) > 0:
                            col_data[i] = col_data[int(after[0])]

        X_clean[:, col_idx] = col_data

    return X_clean.tolist()
