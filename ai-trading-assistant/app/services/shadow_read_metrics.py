"""
Shadow-read metrics collector for Pinecone migration validation.
Compares Chroma vs Pinecone results in parallel (non-blocking).
"""

import time
from dataclasses import asdict, dataclass
from typing import Any

import structlog

logger = structlog.get_logger(__name__)


@dataclass
class ShadowReadMetric:
    """Single shadow-read comparison result."""
    
    query_id: str
    query_timestamp: float
    chroma_latency_ms: float
    pinecone_latency_ms: float
    chroma_doc_count: int
    pinecone_doc_count: int
    top_k_overlap_count: int  # Number of docs in common (top-k)
    chroma_top_doc_ids: list[str]  # IDs of top 1 Chroma result
    pinecone_top_doc_ids: list[str]  # IDs of top 1 Pinecone result
    mrr_delta: float  # Difference in MRR@10 between Chroma and Pinecone
    error_chroma: str | None = None
    error_pinecone: str | None = None
    
    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ShadowReadMetrics:
    """
    Collects and aggregates shadow-read metrics for Chroma vs Pinecone.
    
    Metrics tracked:
    - Latency: p50, p95, p99 for both backends
    - Quality: Top-k overlap %, MRR delta
    - Error rates
    - Cost estimate (queries/API calls)
    """

    def __init__(self, window_size: int = 1000):
        """
        Args:
            window_size: Number of most recent metrics to keep in memory
        """
        self.window_size = window_size
        self.metrics: list[ShadowReadMetric] = []
        self.errors_count = {"chroma": 0, "pinecone": 0}

    def record(self, metric: ShadowReadMetric) -> None:
        """Record a single shadow-read comparison."""
        self.metrics.append(metric)
        
        if metric.error_chroma:
            self.errors_count["chroma"] += 1
        if metric.error_pinecone:
            self.errors_count["pinecone"] += 1
        
        # Keep only last window_size metrics
        if len(self.metrics) > self.window_size:
            self.metrics = self.metrics[-self.window_size :]

    def get_aggregate_stats(self) -> dict[str, Any]:
        """
        Calculate aggregate statistics over the metric window.
        
        Returns: Dict with latency percentiles, quality scores, error rates
        """
        if not self.metrics:
            return {
                "total_queries": 0,
                "chroma_latency_p50_ms": 0,
                "chroma_latency_p95_ms": 0,
                "chroma_latency_p99_ms": 0,
                "pinecone_latency_p50_ms": 0,
                "pinecone_latency_p95_ms": 0,
                "pinecone_latency_p99_ms": 0,
                "top_k_overlap_pct": 0,
                "mrr_delta_mean": 0,
                "error_rate_chroma_pct": 0,
                "error_rate_pinecone_pct": 0,
            }
        
        # Latency percentiles
        chroma_latencies = sorted([m.chroma_latency_ms for m in self.metrics])
        pinecone_latencies = sorted([m.pinecone_latency_ms for m in self.metrics])
        
        def percentile(data: list[float], pct: float) -> float:
            if not data:
                return 0.0
            idx = max(0, int(len(data) * pct / 100) - 1)
            return data[idx]
        
        # Top-k overlap %
        total_overlap = sum(m.top_k_overlap_count for m in self.metrics)
        avg_k = max(1, sum(m.chroma_doc_count for m in self.metrics) / len(self.metrics))
        overlap_pct = (total_overlap / (len(self.metrics) * max(1, int(avg_k)))) * 100 if self.metrics else 0
        
        # MRR delta
        mrr_deltas = [m.mrr_delta for m in self.metrics if m.mrr_delta is not None]
        mrr_delta_mean = sum(mrr_deltas) / len(mrr_deltas) if mrr_deltas else 0
        
        # Error rates
        total = len(self.metrics)
        error_rate_chroma_pct = (self.errors_count["chroma"] / total * 100) if total > 0 else 0
        error_rate_pinecone_pct = (self.errors_count["pinecone"] / total * 100) if total > 0 else 0
        
        return {
            "total_queries": total,
            "chroma_latency_p50_ms": round(percentile(chroma_latencies, 50), 2),
            "chroma_latency_p95_ms": round(percentile(chroma_latencies, 95), 2),
            "chroma_latency_p99_ms": round(percentile(chroma_latencies, 99), 2),
            "pinecone_latency_p50_ms": round(percentile(pinecone_latencies, 50), 2),
            "pinecone_latency_p95_ms": round(percentile(pinecone_latencies, 95), 2),
            "pinecone_latency_p99_ms": round(percentile(pinecone_latencies, 99), 2),
            "top_k_overlap_pct": round(overlap_pct, 2),
            "mrr_delta_mean": round(mrr_delta_mean, 4),
            "error_rate_chroma_pct": round(error_rate_chroma_pct, 2),
            "error_rate_pinecone_pct": round(error_rate_pinecone_pct, 2),
        }

    def check_exit_criteria(self) -> dict[str, Any]:
        """
        Validate if exit criteria for Pinecone migration are met.
        
        Exit criteria (from P3 requirements):
        - p95 latency <= 500 ms
        - Retrieval quality >= Chroma (top-k overlap > 80%)
        - Error rate < 1%
        
        Returns: Dict with criteria status and recommendations
        """
        stats = self.get_aggregate_stats()
        
        criteria = {
            "p95_latency_ok": stats["pinecone_latency_p95_ms"] <= 500,
            "p95_latency_ms": stats["pinecone_latency_p95_ms"],
            "quality_ok": stats["top_k_overlap_pct"] >= 80,
            "quality_overlap_pct": stats["top_k_overlap_pct"],
            "error_rate_ok": stats["error_rate_pinecone_pct"] < 1,
            "error_rate_pct": stats["error_rate_pinecone_pct"],
            "all_criteria_met": False,
        }
        
        criteria["all_criteria_met"] = (
            criteria["p95_latency_ok"]
            and criteria["quality_ok"]
            and criteria["error_rate_ok"]
        )
        
        return criteria

    def reset(self) -> None:
        """Clear all collected metrics."""
        self.metrics.clear()
        self.errors_count = {"chroma": 0, "pinecone": 0}

    def export_metrics(self) -> list[dict[str, Any]]:
        """Export all metrics as list of dicts (for logging/analysis)."""
        return [m.to_dict() for m in self.metrics]
