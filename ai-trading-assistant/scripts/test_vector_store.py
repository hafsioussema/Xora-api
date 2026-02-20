"""
Vector store smoke/performance test.
Inserts 100 prediction documents and verifies retrieval latency.
"""
from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone
from pathlib import Path
import sys

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.core.logging_config import configure_logging
from app.repositories.vector_store_repository import VectorStoreRepository
from app.services.vector_store import VectorStoreService


async def main() -> None:
    configure_logging(debug=False)

    vector_store = VectorStoreService()
    await vector_store.bootstrap_default_collections()
    repo = VectorStoreRepository(vector_store)

    # Insert 100 docs
    base_vec = [0.11, 0.22, 0.33, 0.44]
    now = datetime.now(timezone.utc).isoformat()
    for i in range(100):
        doc = {
            "id": f"perf_pred_{i}",
            "document": f"HBAR prediction sample #{i}",
            "embedding": [base_vec[0] + i * 1e-4, base_vec[1], base_vec[2], base_vec[3]],
            "symbol": "HBAR/USDT",
            "timeframe": "1h",
            "timestamp": now,
        }
        await repo.insert_prediction(doc)

    # Warm-up query
    await vector_store.search("predictions", base_vec, k=5, where={"symbol": "HBAR/USDT"})

    # Measured query (target < 100ms)
    start = time.perf_counter()
    results = await vector_store.search("predictions", base_vec, k=5, where={"symbol": "HBAR/USDT"})
    latency_ms = (time.perf_counter() - start) * 1000

    count = len(results.get("documents", [[]])[0]) if results.get("documents") else 0
    assert count > 0, "Expected at least one search result"
    assert latency_ms < 100, f"Search latency too high: {latency_ms:.2f}ms"

    print(f"Inserted 100 docs successfully.")
    print(f"Search latency: {latency_ms:.2f}ms")
    print("Vector store test passed.")


if __name__ == "__main__":
    asyncio.run(main())
