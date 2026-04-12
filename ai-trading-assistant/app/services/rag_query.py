"""Simple RAG query helper for smoke tests."""
from __future__ import annotations

from app.services.embedding import EmbeddingService
from app.services.vector_store import VectorStoreService


class RAGQueryService:
    def __init__(self, vector_store: VectorStoreService | None = None, embedding_service: EmbeddingService | None = None):
        self.vector_store = vector_store or VectorStoreService()
        self.embedding_service = embedding_service or EmbeddingService()

    async def retrieve_documents(self, query: str, collection: str, top_k: int = 5, filters: dict | None = None) -> list[dict]:
        vector = await self.embedding_service.embed_text(query)
        raw = await self.vector_store.search(collection, vector, k=top_k, where=filters)
        docs = (raw.get("documents") or [[]])[0]
        metas = (raw.get("metadatas") or [[]])[0]
        distances = (raw.get("distances") or [[]])[0]
        results = []
        for idx, text in enumerate(docs):
            results.append({"content": text, "metadata": metas[idx] if idx < len(metas) else {}, "similarity_score": 1.0 - float(distances[idx]) if idx < len(distances) else 0.0})
        return results
