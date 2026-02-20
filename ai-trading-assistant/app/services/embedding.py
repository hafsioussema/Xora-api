"""
Embedding service for text vectors.
Default backend is a fast local hashing-based embedding (no external API call).
"""
from __future__ import annotations

import hashlib
import math
import re
from typing import Iterable


class EmbeddingService:
    def __init__(self, dimension: int = 768):
        self.dimension = dimension
        self._token_re = re.compile(r"[a-zA-Z0-9_]+")
        self._stopwords = {
            "the",
            "a",
            "an",
            "is",
            "are",
            "was",
            "were",
            "to",
            "in",
            "on",
            "at",
            "for",
            "of",
            "and",
            "or",
            "with",
        }
        # Light normalization to make semantically close texts nearer.
        self._norm_map = {
            "up": "bullish",
            "going": "bullish",
            "rise": "bullish",
            "rising": "bullish",
            "bull": "bullish",
            "down": "bearish",
            "fall": "bearish",
            "falling": "bearish",
            "drop": "bearish",
        }

    def _normalize_tokens(self, text: str) -> list[str]:
        raw = [t.lower() for t in self._token_re.findall(text)]
        tokens = []
        for token in raw:
            token = self._norm_map.get(token, token)
            if token not in self._stopwords:
                tokens.append(token)
        return tokens

    def _hash_index_sign(self, token: str) -> tuple[int, float]:
        digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
        value = int.from_bytes(digest, "big", signed=False)
        idx = value % self.dimension
        sign = 1.0 if ((value >> 1) & 1) == 0 else -1.0
        return idx, sign

    def _embed_tokens(self, tokens: Iterable[str]) -> list[float]:
        vec = [0.0] * self.dimension
        for token in tokens:
            idx, sign = self._hash_index_sign(token)
            vec[idx] += sign

        # L2 normalize for cosine similarity stability
        norm = math.sqrt(sum(v * v for v in vec))
        if norm > 0:
            vec = [v / norm for v in vec]
        return vec

    async def embed_text(self, text: str) -> list[float]:
        tokens = self._normalize_tokens(text)
        return self._embed_tokens(tokens)

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        return [await self.embed_text(t) for t in texts]

