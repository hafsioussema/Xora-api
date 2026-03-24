"""
Embedding service tests:
1) single embedding shape
2) batch embedding shape
3) latency
4) semantic similarity
"""
from __future__ import annotations

import asyncio
import time
from pathlib import Path
import sys

from sklearn.metrics.pairwise import cosine_similarity

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.services.embedding import EmbeddingService


async def main() -> None:
    embedding_service = EmbeddingService()
    dim = embedding_service.dimension

    # 2.4 single text
    text = "HBAR is bullish because RSI is oversold"
    embedding = await embedding_service.embed_text(text)
    assert len(embedding) == dim
    print("Single embedding length:", len(embedding))

    # 2.5 batch
    texts = ["Text 1", "Text 2", "Text 3"]
    embeddings = await embedding_service.embed_batch(texts)
    assert len(embeddings) == 3
    assert len(embeddings[0]) == dim
    print("Batch embedding count:", len(embeddings))
    print("Batch embedding length[0]:", len(embeddings[0]))

    # 2.6 latency
    long_text = ("HBAR market structure remains constructive with strong momentum. " * 200).strip()
    start = time.perf_counter()
    _ = await embedding_service.embed_text(long_text)
    latency_ms = (time.perf_counter() - start) * 1000
    print(f"Embedding latency: {latency_ms:.2f}ms")
    assert latency_ms < 1000, "Latency is above 1000ms"

    # 2.7 similarity
    emb1 = await embedding_service.embed_text("HBAR is bullish")
    emb2 = await embedding_service.embed_text("HBAR is going up")
    similarity = cosine_similarity([emb1], [emb2])[0][0]
    print(f"Cosine similarity: {similarity:.4f}")
    assert similarity > 0.5, f"Similarity too low: {similarity:.4f}"

    print("Embedding tests passed.")


if __name__ == "__main__":
    asyncio.run(main())
