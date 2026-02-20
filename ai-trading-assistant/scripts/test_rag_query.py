"""
Day 5 RAG query testing:
- retrieval checks
- context assembly checks
- manual relevance checks
- performance checks (<500ms end-to-end)
"""
from __future__ import annotations

import asyncio
import time
from pathlib import Path
import sys

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.core.logging_config import configure_logging
from app.services.embedding import EmbeddingService
from app.services.rag_context_assembler import ContextAssembler
from app.services.rag_query import RAGQueryService
from app.services.vector_store import VectorStoreService


def _safe_text(text: str) -> str:
    return text.encode("cp1252", errors="replace").decode("cp1252")


async def _ensure_collection_has_docs(
    vector_store: VectorStoreService,
    embedding_service: EmbeddingService,
    collection_name: str,
    seed_texts: list[str],
) -> None:
    col = await vector_store.create_collection(collection_name)
    if col.count() > 0:
        return

    docs = []
    for i, text in enumerate(seed_texts):
        emb = await embedding_service.embed_text(text)
        docs.append(
            {
                "id": f"{collection_name}_seed_{i}",
                "document": text,
                "embedding": emb,
                "metadata": {
                    "symbol": "HBAR/USDT",
                    "timeframe": "1h",
                    "type": collection_name.rstrip("s"),
                    "timestamp": "2026-02-19T12:00:00+00:00",
                },
            }
        )
    await vector_store.add_documents(collection_name, docs)


async def main() -> None:
    configure_logging(debug=False)

    vector_store = VectorStoreService()
    await vector_store.bootstrap_default_collections()
    embedding_service = EmbeddingService()

    # Seed empty collections required by test_queries
    await _ensure_collection_has_docs(
        vector_store,
        embedding_service,
        "risk_signals",
        [
            "Risk level is moderate because volatility increased.",
            "Risk level is high due to drawdown breach and weak sentiment.",
        ],
    )
    await _ensure_collection_has_docs(
        vector_store,
        embedding_service,
        "historical_patterns",
        [
            "Historical pattern: HBAR rebounds after RSI oversold zones.",
            "Historical pattern: bullish continuation after volume spike.",
        ],
    )
    await _ensure_collection_has_docs(
        vector_store,
        embedding_service,
        "market_data",
        [
            "Market data: HBAR close price increased with higher volume.",
            "Market data: HBAR experienced consolidation before breakout.",
        ],
    )

    rag_query_service = RAGQueryService(vector_store, embedding_service)
    context_assembler = ContextAssembler()

    test_queries = [
        ("Why is HBAR bullish?", "predictions"),
        ("What's the risk level?", "risk_signals"),
        ("Similar patterns in history?", "historical_patterns"),
        ("Latest alerts?", "alerts"),
        ("What happened recently?", "market_data"),
    ]

    print("=== Retrieval Tests ===")
    for query, collection in test_queries:
        results = await rag_query_service.retrieve_documents(query, collection, top_k=5)
        print(f"\nQuery: {query}")
        print(f"Retrieved {len(results)} documents")
        for doc in results[:3]:
            content_preview = _safe_text(doc["content"][:100])
            print(f"  - {content_preview}... (similarity: {doc['similarity_score']:.2f})")
        assert len(results) > 0, f"No results for {query}"

    print("\n=== Context Assembly Tests ===")
    for query, collection in test_queries:
        results = await rag_query_service.retrieve_documents(query, collection, top_k=5)
        context = await context_assembler.assemble_context(results)
        print(f"\nQuery: {query}")
        print(f"Context tokens: {context['token_count']}")
        print(f"Documents in context: {context['document_count']}")
        print(f"Context preview: {_safe_text(context['context'][:200])}...")

    print("\n=== Relevance Manual Check ===")
    bullish_results = await rag_query_service.retrieve_documents(
        "Why is HBAR bullish?",
        "predictions",
        top_k=5,
    )
    preview = " | ".join([r["content"][:80] for r in bullish_results[:3]])
    print(f"Bullish query preview: {_safe_text(preview)}")

    print("\n=== Performance Checks ===")
    for query, collection in test_queries:
        start = time.perf_counter()
        results = await rag_query_service.retrieve_documents(query, collection, top_k=5)
        context = await context_assembler.assemble_context(results)
        latency_ms = (time.perf_counter() - start) * 1000
        print(f"{query}: {latency_ms:.1f}ms")
        assert latency_ms < 500, f"Too slow: {latency_ms:.1f}ms"

    print("\nRAG query tests passed.")


if __name__ == "__main__":
    asyncio.run(main())
