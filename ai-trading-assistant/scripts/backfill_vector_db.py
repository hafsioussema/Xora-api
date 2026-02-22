"""
Initial vector DB backfill script.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
import sys

from motor.motor_asyncio import AsyncIOMotorClient

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.config import settings
from app.core.logging_config import configure_logging
from app.services.embedding import EmbeddingService
from app.services.rag_ingestion import RAGIngestionService
from app.services.vector_store import VectorStoreService


async def main() -> None:
    configure_logging(debug=False)

    mongo = AsyncIOMotorClient(settings.mongo_uri, serverSelectionTimeoutMS=30000)
    db = mongo[settings.mongo_db_name]

    await mongo.admin.command("ping")

    vector_store = VectorStoreService()
    await vector_store.bootstrap_default_collections()
    embedding_service = EmbeddingService()
    print(
        f"Embedding model: {embedding_service.model_name} "
        f"(dim={embedding_service.dimension})"
    )

    ingestion_service = RAGIngestionService(db, vector_store, embedding_service)
    summary = await ingestion_service.ingest_all(
        limit_per_collection=1000,
        reset_collections=True,
    )
    print("Collections reset and re-indexed with current embedding/chunking settings.")

    print(f"Ingested {summary['predictions']} predictions")
    print(f"Ingested {summary['explanations']} explanations")
    print(f"Ingested {summary['alerts']} alerts")
    print("Backfill complete!")

    mongo.close()


if __name__ == "__main__":
    asyncio.run(main())
