"""
Pinecone vector store service for P3 migration.
Provides async wrapper around Pinecone's Python client.
"""

import asyncio
from typing import Any

import structlog
from pinecone import Pinecone, ServerlessSpec

from app.config import settings

logger = structlog.get_logger(__name__)


class PineconeVectorService:
    """Async wrapper for Pinecone vector store operations."""

    def __init__(self, api_key: str | None = None, index_name: str | None = None):
        """
        Initialize Pinecone client.
        
        Args:
            api_key: Pinecone API key (defaults to settings.rag_pinecone_api_key)
            index_name: Index name (defaults to settings.rag_pinecone_index_name)
        """
        self.api_key = api_key or settings.rag_pinecone_api_key
        self.index_name = index_name or settings.rag_pinecone_index_name
        self.namespace = settings.rag_pinecone_namespace or None
        
        if not self.api_key:
            raise ValueError("Pinecone API key not configured (rag_pinecone_api_key)")
        
        self.client = Pinecone(api_key=self.api_key)
        self.index = None
        self._dimension = 384  # Default: all-MiniLM-L6-v2

    async def initialize_index(self, dimension: int = 384, force_reset: bool = False) -> bool:
        """
        Initialize or validate the Pinecone index.
        
        Args:
            dimension: Embedding dimension (default 384 for all-MiniLM-L6-v2)
            force_reset: Drop and recreate index if it exists
            
        Returns:
            True if index is ready, False on error
        """
        try:
            self._dimension = dimension
            
            # List existing indexes
            existing_indexes = self.client.list_indexes()
            index_names = [idx.get("name") for idx in existing_indexes.indexes] if existing_indexes else []
            
            if force_reset and self.index_name in index_names:
                logger.info("pinecone_reset_index", index=self.index_name)
                self.client.delete_index(self.index_name)
                # Wait for deletion
                await asyncio.sleep(2)
            
            if self.index_name not in index_names:
                logger.info("pinecone_create_index", index=self.index_name, dimension=dimension)
                self.client.create_index(
                    name=self.index_name,
                    dimension=dimension,
                    metric="cosine",
                    spec=ServerlessSpec(
                        cloud="aws",
                        region="us-east-1",
                    ),
                )
                # Wait for index to be ready
                await asyncio.sleep(2)
            
            self.index = self.client.Index(self.index_name)
            logger.info("pinecone_index_ready", index=self.index_name)
            return True
            
        except (Exception, ValueError, TypeError, KeyError) as e:
            logger.error("pinecone_index_initialization_failed", error=str(e))
            return False

    async def upsert(self, vectors: list[tuple[str, list[float], dict[str, Any]]]) -> int:
        """
        Upsert vectors into Pinecone.
        
        Args:
            vectors: List of (id, embedding, metadata) tuples
            
        Returns:
            Number of vectors upserted
        """
        if not self.index:
            logger.warning("pinecone_index_not_initialized")
            return 0
        
        try:
            # Convert to Pinecone format
            upsert_data = [
                {"id": v[0], "values": v[1], "metadata": v[2]}
                for v in vectors
            ]
            
            # Batch upsert in chunks (Pinecone limit ~100 per request)
            batch_size = 100
            upserted_count = 0
            
            for i in range(0, len(upsert_data), batch_size):
                batch = upsert_data[i : i + batch_size]
                await asyncio.to_thread(self.index.upsert, vectors=batch, namespace=self.namespace)
                upserted_count += len(batch)
            
            logger.info("pinecone_upsert", count=upserted_count, index=self.index_name)
            return upserted_count
            
        except (Exception, ValueError, TypeError, KeyError) as e:
            logger.error("pinecone_upsert_failed", error=str(e), count=len(vectors))
            return 0

    async def query(
        self,
        vector: list[float],
        top_k: int = 10,
        filter_metadata: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """
        Query Pinecone for similar vectors.
        
        Args:
            vector: Query embedding
            top_k: Number of results to return
            filter_metadata: Optional metadata filter
            
        Returns:
            List of results with id, score, and metadata
        """
        if not self.index:
            logger.warning("pinecone_index_not_initialized")
            return []
        
        try:
            # Convert metadata filter to Pinecone format if needed
            # Pinecone uses simple JSON filters: {"field": "value"} or {"field": {"$eq": "value"}}
            result = await asyncio.to_thread(
                self.index.query,
                vector=vector,
                top_k=top_k,
                namespace=self.namespace,
                filter=filter_metadata,
                include_metadata=True,
            )
            
            # Normalize result format
            matches = result.get("matches", []) if result else []
            normalized = [
                {
                    "id": m.get("id"),
                    "score": m.get("score", 0.0),
                    "metadata": m.get("metadata", {}),
                }
                for m in matches
            ]
            
            logger.info("pinecone_query", top_k=top_k, returned=len(normalized), index=self.index_name)
            return normalized
            
        except (Exception, ValueError, TypeError, KeyError) as e:
            logger.error("pinecone_query_failed", error=str(e), top_k=top_k)
            return []

    async def delete(self, ids: list[str]) -> int:
        """
        Delete vectors from Pinecone.
        
        Args:
            ids: List of vector IDs to delete
            
        Returns:
            Number of vectors deleted
        """
        if not self.index:
            logger.warning("pinecone_index_not_initialized")
            return 0
        
        try:
            batch_size = 100
            deleted_count = 0
            
            for i in range(0, len(ids), batch_size):
                batch = ids[i : i + batch_size]
                await asyncio.to_thread(self.index.delete, ids=batch, namespace=self.namespace)
                deleted_count += len(batch)
            
            logger.info("pinecone_delete", count=deleted_count, index=self.index_name)
            return deleted_count
            
        except (Exception, ValueError, TypeError, KeyError) as e:
            logger.error("pinecone_delete_failed", error=str(e), count=len(ids))
            return 0

    async def describe_index_stats(self) -> dict[str, Any] | None:
        """Get index statistics."""
        if not self.index:
            return None
        
        try:
            stats = await asyncio.to_thread(self.index.describe_index_stats)
            return stats
        except (Exception, ValueError, TypeError, KeyError) as e:
            logger.error("pinecone_describe_index_stats_failed", error=str(e))
            return None

    async def health_check(self) -> bool:
        """Check if Pinecone index is accessible and healthy."""
        try:
            stats = await self.describe_index_stats()
            return stats is not None
        except Exception:
            return False
