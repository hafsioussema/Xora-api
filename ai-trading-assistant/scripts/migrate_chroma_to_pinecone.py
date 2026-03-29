#!/usr/bin/env python3
"""
Migration script: Copy all data from Chroma to Pinecone.
Used for initial seeding of Pinecone index during P3 rollout.

Usage:
    python scripts/migrate_chroma_to_pinecone.py --full-reset
    python scripts/migrate_chroma_to_pinecone.py --collections predictions,market_data
"""

import asyncio
import sys
from argparse import ArgumentParser
from pathlib import Path

# Add parent directory to path to import app modules
sys.path.insert(0, str(Path(__file__).parent.parent))

import structlog

from app.config import settings
from app.services.embedding import EmbeddingService
from app.services.pinecone_vector_service import PineconeVectorService
from app.services.vector_store import VectorStoreService

logger = structlog.get_logger(__name__)


class ChromaToPineconeMigrator:
    """Handles migration of documents from Chroma to Pinecone."""

    def __init__(self, chroma_service: VectorStoreService, pinecone_service: PineconeVectorService):
        self.chroma = chroma_service
        self.pinecone = pinecone_service

    async def migrate_collection(self, collection_name: str) -> dict[str, int]:
        """
        Migrate a single collection from Chroma to Pinecone.
        
        Args:
            collection_name: Name of the collection to migrate
            
        Returns:
            Dict with migration stats (migratedCount, errorCount, skippedCount)
        """
        stats = {
            "collection": collection_name,
            "migrated_count": 0,
            "error_count": 0,
            "skipped_count": 0,
        }
        
        try:
            # Get Chroma collection
            chroma_collection = await self.chroma.create_collection(collection_name)
            logger.info("migration_starting", collection=collection_name)
            
            # Fetch all documents from Chroma
            # Note: Chroma's get() method retrieves all documents
            chroma_docs = chroma_collection.get()
            
            if not chroma_docs or not chroma_docs.get("ids"):
                logger.info("migration_empty_collection", collection=collection_name)
                return stats
            
            ids = chroma_docs.get("ids", [])
            embeddings = chroma_docs.get("embeddings", [])
            documents = chroma_docs.get("documents", [])
            metadatas = chroma_docs.get("metadatas", [])
            
            logger.info(
                "migration_fetched_chroma",
                collection=collection_name,
                document_count=len(ids),
            )
            
            # Prepare vectors for Pinecone
            vectors_to_upsert = []
            
            for i, doc_id in enumerate(ids):
                try:
                    embedding = embeddings[i] if i < len(embeddings) else None
                    metadata = metadatas[i] if i < len(metadatas) else {}
                    document = documents[i] if i < len(documents) else ""
                    
                    if not embedding:
                        stats["skipped_count"] += 1
                        continue
                    
                    # Enrich metadata with document content
                    enriched_metadata = {
                        **(metadata or {}),
                        "content": document,
                        "collection": collection_name,
                    }
                    
                    vectors_to_upsert.append((doc_id, embedding, enriched_metadata))
                    
                except Exception as e:
                    logger.warning("migration_document_error", error=str(e), doc_id=doc_id)
                    stats["error_count"] += 1
                    continue
            
            # Upsert to Pinecone in batches
            if vectors_to_upsert:
                batch_size = 100
                for batch_start in range(0, len(vectors_to_upsert), batch_size):
                    batch = vectors_to_upsert[batch_start : batch_start + batch_size]
                    try:
                        count = await self.pinecone.upsert(batch)
                        stats["migrated_count"] += count
                        logger.info(
                            "migration_batch_complete",
                            collection=collection_name,
                            batch_start=batch_start,
                            batch_size=len(batch),
                        )
                    except Exception as e:
                        logger.error(
                            "migration_batch_failed",
                            error=str(e),
                            batch_start=batch_start,
                        )
                        stats["error_count"] += len(batch)
            
            logger.info("migration_collection_complete", **stats)
            return stats
            
        except Exception as e:
            logger.error("migration_collection_failed", error=str(e), collection=collection_name)
            stats["error_count"] = -1  # Sentinel for total failure
            return stats

    async def migrate_all(self, collections: list[str] | None = None) -> dict[str, any]:
        """
        Migrate all or specified collections.
        
        Args:
            collections: List of collection names. If None, migrate all defaults.
            
        Returns:
            Aggregated migration stats
        """
        if not collections:
            collections = [
                "predictions",
                "explanations",
                "alerts",
                "historical_patterns",
                "market_data",
            ]
        
        summary = {
            "total_collections": len(collections),
            "migrated_collections": 0,
            "failed_collections": 0,
            "total_migrated_docs": 0,
            "total_errors": 0,
            "total_skipped": 0,
            "details": [],
        }
        
        logger.info("migration_starting_all", collections=collections)
        
        for collection_name in collections:
            result = await self.migrate_collection(collection_name)
            summary["details"].append(result)
            
            if result["error_count"] == -1:
                summary["failed_collections"] += 1
            else:
                summary["migrated_collections"] += 1
                summary["total_migrated_docs"] += result["migrated_count"]
                summary["total_errors"] += result["error_count"]
                summary["total_skipped"] += result["skipped_count"]
        
        logger.info("migration_all_complete", **summary)
        return summary


async def main():
    """CLI entry point."""
    parser = ArgumentParser(description="Migrate documents from Chroma to Pinecone")
    parser.add_argument(
        "--full-reset",
        action="store_true",
        help="Reset Pinecone index before migration (destructive)",
    )
    parser.add_argument(
        "--collections",
        type=str,
        help="Comma-separated list of collections to migrate (default: all)",
    )
    
    args = parser.parse_args()
    
    # Configure structlog
    structlog.configure(
        processors=[
            structlog.processors.JSONRenderer(),
        ],
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(),
    )
    
    try:
        # Initialize services
        logger.info("migration_initializing")
        
        chroma_service = VectorStoreService(persist_directory="./chroma_data")
        pinecone_service = PineconeVectorService(
            api_key=settings.rag_pinecone_api_key,
            index_name=settings.rag_pinecone_index_name,
        )
        
        # Initialize Pinecone index
        if not await pinecone_service.initialize_index(dimension=384, force_reset=args.full_reset):
            logger.error("migration_pinecone_init_failed")
            return 1
        
        # Parse collections
        collections = None
        if args.collections:
            collections = [c.strip() for c in args.collections.split(",") if c.strip()]
        
        # Run migration
        migrator = ChromaToPineconeMigrator(chroma_service, pinecone_service)
        result = await migrator.migrate_all(collections=collections)
        
        # Exit code based on result
        if result["failed_collections"] > 0 or result["total_errors"] > 0:
            logger.error("migration_with_errors", **result)
            return 1
        else:
            logger.info("migration_success", **result)
            return 0
            
    except Exception as e:
        logger.error("migration_fatal_error", error=str(e))
        return 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
