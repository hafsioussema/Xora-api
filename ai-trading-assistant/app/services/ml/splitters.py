"""
Time-series splitting utilities.

Provides chronological holdout and purged walk-forward splits to avoid
look-ahead leakage in financial ML pipelines.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class IndexSplit:
    train_idx: list[int]
    test_idx: list[int]


def temporal_holdout_indices(n_samples: int, test_size: float) -> IndexSplit:
    """Chronological holdout: earliest samples for train, most recent for test."""
    if n_samples < 2:
        raise ValueError("Need at least 2 samples for train/test split")

    raw_test = int(round(n_samples * test_size))
    test_count = max(1, min(n_samples - 1, raw_test))
    train_end = n_samples - test_count

    train_idx = list(range(0, train_end))
    test_idx = list(range(train_end, n_samples))
    return IndexSplit(train_idx=train_idx, test_idx=test_idx)


def purged_walk_forward_indices(
    n_samples: int,
    n_splits: int,
    purge_gap: int = 0,
    min_train_size: int = 20,
) -> list[IndexSplit]:
    """
    Expanding-window walk-forward splits with an optional purge gap.

    Each fold trains on [0, train_end) and tests on [train_end + purge_gap, test_end),
    so there is no overlap between train and test windows.
    """
    if n_samples <= 0:
        return []

    n_splits = max(2, int(n_splits))
    purge_gap = max(0, int(purge_gap))
    min_train_size = max(1, int(min_train_size))

    # Target roughly equal test windows across folds.
    test_window = max(1, n_samples // (n_splits + 1))

    splits: list[IndexSplit] = []
    for fold in range(n_splits):
        train_end = test_window * (fold + 1)
        if train_end < min_train_size:
            continue

        test_start = train_end + purge_gap
        test_end = min(test_start + test_window, n_samples)

        if test_start >= n_samples or test_end <= test_start:
            continue

        train_idx = list(range(0, train_end))
        test_idx = list(range(test_start, test_end))
        if not train_idx or not test_idx:
            continue

        splits.append(IndexSplit(train_idx=train_idx, test_idx=test_idx))

    return splits


class PurgedTimeSeriesCV:
    """
    sklearn-compatible cross-validator using purged walk-forward splits.

    Drop-in replacement for cv=3 inside GridSearchCV to prevent
    random-shuffle temporal leakage (audit fix F-02).

    Usage:
        cv = PurgedTimeSeriesCV(n_splits=3, purge_gap=1)
        GridSearchCV(estimator, param_grid, cv=cv, ...)
    """

    def __init__(self, n_splits: int = 3, purge_gap: int = 1, min_train_size: int = 20):
        self.n_splits = max(2, int(n_splits))
        self.purge_gap = max(0, int(purge_gap))
        self.min_train_size = max(1, int(min_train_size))

    def split(self, X, y=None, groups=None):
        """Yield (train_indices, test_indices) for each fold."""
        n_samples = len(X) if hasattr(X, "__len__") else X.shape[0]
        splits = purged_walk_forward_indices(
            n_samples=n_samples,
            n_splits=self.n_splits,
            purge_gap=self.purge_gap,
            min_train_size=self.min_train_size,
        )
        for s in splits:
            yield s.train_idx, s.test_idx

    def get_n_splits(self, X=None, y=None, groups=None) -> int:
        return self.n_splits

