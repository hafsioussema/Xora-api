"""
Service container for singleton-style app services.
"""
from __future__ import annotations

import asyncio
from typing import Optional

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.services.chat_agent import ChatAgentService


class ServiceContainer:
    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._initialized = False
        self._db: Optional[AsyncIOMotorDatabase] = None
        self._agent_service: Optional[ChatAgentService] = None

    async def initialize(self, db: AsyncIOMotorDatabase) -> None:
        if self._initialized and self._agent_service is not None:
            return
        async with self._lock:
            if self._initialized and self._agent_service is not None:
                return
            self._db = db
            self._agent_service = ChatAgentService(db)
            self._initialized = True

    def get_agent_service(self) -> ChatAgentService:
        if not self._initialized or self._agent_service is None:
            raise RuntimeError("ServiceContainer not initialized")
        return self._agent_service

    async def close_all(self) -> None:
        async with self._lock:
            if self._agent_service is not None:
                try:
                    await self._agent_service.close()
                except Exception:
                    pass
            self._agent_service = None
            self._db = None
            self._initialized = False

    def is_initialized(self) -> bool:
        return self._initialized and self._agent_service is not None


service_container = ServiceContainer()

