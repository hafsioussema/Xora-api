#!/usr/bin/env python3
"""
Pinecone index setup script for P3 migration.
Creates and configures the Pinecone index before migration.

Usage:
    python scripts/pinecone_index_setup.py --create
    python scripts/pinecone_index_setup.py --check
    python scripts/pinecone_index_setup.py --reset
"""

import sys
from argparse import ArgumentParser
from pathlib import Path

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent.parent))

import asyncio
import structlog

from app.config import settings
from app.services.pinecone_vector_service import PineconeVectorService

logger = structlog.get_logger(__name__)


async def create_index():
    """Create Pinecone index if it doesn't exist."""
    logger.info("creating_pinecone_index")
    
    try:
        service = PineconeVectorService(
            api_key=settings.rag_pinecone_api_key,
            index_name=settings.rag_pinecone_index_name,
        )
        
        success = await service.initialize_index(dimension=384, force_reset=False)
        
        if success:
            logger.info("index_created_successfully", index=settings.rag_pinecone_index_name)
            return 0
        else:
            logger.error("index_creation_failed", index=settings.rag_pinecone_index_name)
            return 1
            
    except Exception as e:
        logger.error("index_creation_error", error=str(e))
        return 1


async def check_index():
    """Check Pinecone index status."""
    logger.info("checking_pinecone_index")
    
    try:
        service = PineconeVectorService(
            api_key=settings.rag_pinecone_api_key,
            index_name=settings.rag_pinecone_index_name,
        )
        
        # Initialize to connect
        await service.initialize_index(dimension=384, force_reset=False)
        
        # Get stats
        stats = await service.describe_index_stats()
        
        if stats:
            logger.info(
                "index_stats",
                index=settings.rag_pinecone_index_name,
                stats=str(stats),
            )
            return 0
        else:
            logger.error("could_not_retrieve_stats", index=settings.rag_pinecone_index_name)
            return 1
            
    except Exception as e:
        logger.error("index_check_error", error=str(e))
        return 1


async def reset_index():
    """Reset (delete and recreate) Pinecone index."""
    logger.warning("resetting_pinecone_index")
    
    try:
        service = PineconeVectorService(
            api_key=settings.rag_pinecone_api_key,
            index_name=settings.rag_pinecone_index_name,
        )
        
        success = await service.initialize_index(dimension=384, force_reset=True)
        
        if success:
            logger.info("index_reset_successfully", index=settings.rag_pinecone_index_name)
            return 0
        else:
            logger.error("index_reset_failed", index=settings.rag_pinecone_index_name)
            return 1
            
    except Exception as e:
        logger.error("index_reset_error", error=str(e))
        return 1


async def main():
    """CLI entry point."""
    parser = ArgumentParser(description="Setup Pinecone index for P3 migration")
    
    # Mutually exclusive group for actions
    actions = parser.add_mutually_exclusive_group(required=True)
    actions.add_argument("--create", action="store_true", help="Create index if not exists")
    actions.add_argument("--check", action="store_true", help="Check index status")
    actions.add_argument("--reset", action="store_true", help="Reset (delete/recreate) index")
    
    args = parser.parse_args()
    
    # Configure structlog
    structlog.configure(
        processors=[
            structlog.processors.JSONRenderer(),
        ],
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(),
    )
    
    # Validate config
    if not settings.rag_pinecone_api_key:
        logger.error("missing_pinecone_api_key")
        return 1
    
    if not settings.rag_pinecone_index_name:
        logger.error("missing_pinecone_index_name")
        return 1
    
    logger.info("pinecone_config", index=settings.rag_pinecone_index_name, namespace=settings.rag_pinecone_namespace or "default")
    
    # Execute action
    if args.create:
        return await create_index()
    elif args.check:
        return await check_index()
    elif args.reset:
        return await reset_index()
    
    return 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
