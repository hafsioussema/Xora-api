"""
RAG query retrieval service.
"""
from __future__ import annotations

from typing import Any

from app.services.embedding import EmbeddingService
from app.services.vector_store import VectorStoreService


class RAGQueryService:
    def __init__(self, vector_store: VectorStoreService, embedding_service: EmbeddingService):
        self.vector_store = vector_store
        self.embedding_service = embedding_service

    async def retrieve_documents(
        self,
        query: str,
        collection_name: str,
        top_k: int = 5,
        filters: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """
        Query vector store and return top-k similar documents.
        """
        query_embedding = await self.embedding_service.embed_text(query)
        results = await self.vector_store.search(
            collection_name=collection_name,
            query_vector=query_embedding,
            k=top_k,
            filters=filters,
        )

        ids = results.get("ids", [[]])[0] if results.get("ids") else []
        docs = results.get("documents", [[]])[0] if results.get("documents") else []
        metas = results.get("metadatas", [[]])[0] if results.get("metadatas") else []
        distances = results.get("distances", [[]])[0] if results.get("distances") else []

        output: list[dict[str, Any]] = []
        for i, content in enumerate(docs):
            distance = float(distances[i]) if i < len(distances) and distances[i] is not None else 1.0
            similarity_score = 1.0 / (1.0 + distance)
            metadata = metas[i] if i < len(metas) else {}
            output.append(
                {
                    "id": ids[i] if i < len(ids) else None,
                    "content": content,
                    "metadata": metadata or {},
                    "type": (metadata or {}).get("type", collection_name),
                    "timestamp": (metadata or {}).get("timestamp"),
                    "similarity_score": similarity_score,
                    "distance": distance,
                }
            )
        return output

