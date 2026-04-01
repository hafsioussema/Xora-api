"""
Embedding service for semantic text vectors based on sentence-transformers.
"""
from __future__ import annotations

import asyncio
from typing import Any

from sentence_transformers import SentenceTransformer

from app.config import settings


class EmbeddingService:
    def __init__(self, model_name: str | None = None):
        selected_model = model_name or settings.embedding_model_name
        self.model = SentenceTransformer(selected_model)
        self.model_name = selected_model
        self.dimension = int(self.model.get_sentence_embedding_dimension())

    @staticmethod
    def _as_list(vectors: Any) -> list[list[float]]:
        # sentence-transformers returns numpy arrays; convert for JSON/Chroma compatibility.
        return vectors.tolist() if hasattr(vectors, "tolist") else vectors

    async def embed_text(self, text: str) -> list[float]:
        vectors = await asyncio.to_thread(
            self.model.encode,
            [text],
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        return self._as_list(vectors)[0]

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        vectors = await asyncio.to_thread(
            self.model.encode,
            texts,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        return self._as_list(vectors)
