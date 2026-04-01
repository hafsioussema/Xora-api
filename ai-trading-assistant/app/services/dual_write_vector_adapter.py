"""
Dual-write adapter for simultaneous Chroma + Pinecone writes.
Ensures no data loss: Chroma always succeeds, Pinecone is best-effort.
"""

from typing import Any

import structlog

from app.services.pinecone_vector_service import PineconeVectorService
from app.services.vector_store import VectorStoreService

logger = structlog.get_logger(__name__)


class DualWriteVectorAdapter:
    """
    Wrapper that writes to both Chroma (primary) and Pinecone (optional) simultaneously.
    
    Strategy:
    - Chroma write is required to succeed (critical path)
    - Pinecone write is best-effort (non-blocking, silent failure on error)
    - Returns success if Chroma succeeded, regardless of Pinecone
    """

    def __init__(
        self,
        chroma_service: VectorStoreService,
        pinecone_service: PineconeVectorService | None = None,
    ):
        self.chroma = chroma_service
        self.pinecone = pinecone_service
        
    async def add_documents(
        self,
        collection_name: str,
        documents: list[dict[str, Any]],
        write_to_pinecone: bool = True,
    ) -> tuple[bool, dict[str, Any]]:
        """
        Add documents to both Chroma and Pinecone.
        
        Args:
            collection_name: Collection name (used by Chroma; ignored by Pinecone)
            documents: List of documents in Chroma format:
                      {"id": str, "document": str, "embedding": list, "metadata": dict}
            write_to_pinecone: Whether to also write to Pinecone
            
        Returns:
            (success: bool, stats: dict with write counts and errors)
        """
        stats = {
            "collection": collection_name,
            "chroma_count": 0,
            "pinecone_count": 0,
            "chroma_error": None,
            "pinecone_error": None,
        }
        
        # Write to Chroma (critical path)
        try:
            await self.chroma.add_documents(collection_name, documents)
            stats["chroma_count"] = len(documents)
            logger.info("dual_write_chroma_success", documents=len(documents), collection=collection_name)
        except Exception as e:
            stats["chroma_error"] = str(e)
            logger.error("dual_write_chroma_failed", error=str(e), collection=collection_name)
            return False, stats
        
        # Write to Pinecone (optional, non-blocking)
        if write_to_pinecone and self.pinecone:
            try:
                vectors = [
                    (
                        doc.get("id", ""),
                        doc.get("embedding", []),
                        doc.get("metadata", {}),
                    )
                    for doc in documents
                    if doc.get("id") and doc.get("embedding")
                ]
                
                if vectors:
                    count = await self.pinecone.upsert(vectors)
                    stats["pinecone_count"] = count
                    logger.info("dual_write_pinecone_success", documents=count, collection=collection_name)
                    
            except Exception as e:
                stats["pinecone_error"] = str(e)
                logger.warning(
                    "dual_write_pinecone_failed",
                    error=str(e),
                    collection=collection_name,
                    documents=len(documents),
                )
                # Non-fatal: continue without Pinecone
        
        return True, stats

    async def delete_documents(
        self,
        collection_name: str,
        document_ids: list[str],
        delete_from_pinecone: bool = True,
    ) -> tuple[bool, dict[str, Any]]:
        """
        Delete documents from both Chroma and Pinecone.
        
        Args:
            collection_name: Collection name
            document_ids: List of document IDs to delete
            delete_from_pinecone: Whether to also delete from Pinecone
            
        Returns:
            (success: bool, stats: dict)
        """
        stats = {
            "collection": collection_name,
            "chroma_count": 0,
            "pinecone_count": 0,
            "chroma_error": None,
            "pinecone_error": None,
        }
        
        # Delete from Chroma (critical path)
        try:
            collection = await self.chroma.create_collection(collection_name)
            # Chroma delete_by_id_batch
            await self.chroma.client.delete(ids=document_ids, where=None)
            stats["chroma_count"] = len(document_ids)
            logger.info("dual_delete_chroma_success", documents=len(document_ids), collection=collection_name)
        except Exception as e:
            stats["chroma_error"] = str(e)
            logger.error("dual_delete_chroma_failed", error=str(e), collection=collection_name)
            # Continue anyway—Pinecone might still have data for cleanup
        
        # Delete from Pinecone (optional)
        if delete_from_pinecone and self.pinecone:
            try:
                count = await self.pinecone.delete(document_ids)
                stats["pinecone_count"] = count
                logger.info("dual_delete_pinecone_success", documents=count, collection=collection_name)
            except Exception as e:
                stats["pinecone_error"] = str(e)
                logger.warning(
                    "dual_delete_pinecone_failed",
                    error=str(e),
                    collection=collection_name,
                    documents=len(document_ids),
                )
        
        return True, stats
