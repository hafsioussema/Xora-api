"""Unit tests for time-series splitters used by ML training."""

import unittest

from app.services.ml.splitters import temporal_holdout_indices, purged_walk_forward_indices


class TestTimeSeriesSplitters(unittest.TestCase):
    def test_temporal_holdout_is_chronological(self):
        split = temporal_holdout_indices(n_samples=100, test_size=0.2)
        self.assertEqual(len(split.train_idx), 80)
        self.assertEqual(len(split.test_idx), 20)
        self.assertLess(max(split.train_idx), min(split.test_idx))

    def test_temporal_holdout_keeps_test_in_tail(self):
        split = temporal_holdout_indices(n_samples=10, test_size=0.3)
        self.assertEqual(split.test_idx, [7, 8, 9])

    def test_purged_walk_forward_no_overlap_or_leakage(self):
        splits = purged_walk_forward_indices(n_samples=200, n_splits=4, purge_gap=2, min_train_size=20)
        self.assertGreaterEqual(len(splits), 2)

        for s in splits:
            self.assertTrue(set(s.train_idx).isdisjoint(set(s.test_idx)))
            self.assertLess(max(s.train_idx), min(s.test_idx))
            self.assertGreaterEqual(min(s.test_idx) - max(s.train_idx), 3)  # includes purge gap

    def test_purged_walk_forward_is_deterministic(self):
        a = purged_walk_forward_indices(n_samples=180, n_splits=3, purge_gap=1, min_train_size=20)
        b = purged_walk_forward_indices(n_samples=180, n_splits=3, purge_gap=1, min_train_size=20)
        self.assertEqual(a, b)


if __name__ == "__main__":
    unittest.main()
