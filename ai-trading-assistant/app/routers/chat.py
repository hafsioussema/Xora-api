from fastapi import APIRouter, Depends, HTTPException, Body
from typing import List, Dict, Any, Optional
from pydantic import BaseModel, Field
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.dependencies import get_database
from app.services.chat_agent import ChatAgentService
from app.services.sandbox import SandboxService

router = APIRouter(prefix="/api/v1", tags=["Chat & Sandbox"])

class ChatMessageRequest(BaseModel):
    message: str = Field(..., example="What is the price of HBAR?")
    history: List[Dict[str, str]] = Field(default=[], example=[{"role": "user", "content": "Hi"}])
    user_id: str = Field(default="default")

class SandboxResetRequest(BaseModel):
    user_id: str = Field(default="default")

def _get_agent_service(db: AsyncIOMotorDatabase = Depends(get_database)) -> ChatAgentService:
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")
    return ChatAgentService(db)

def _get_sandbox_service(db: AsyncIOMotorDatabase = Depends(get_database)) -> SandboxService:
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")
    return SandboxService(db)

@router.post("/chat/message")
async def chat_message(
    request: ChatMessageRequest,
    agent: ChatAgentService = Depends(_get_agent_service)
):
    """
    Send a message to the AI Trading Agent.
    The agent can check prices, run predictions, and execute sandbox trades.
    """
    result = await agent.process_message(request.message, request.history, request.user_id)
    return result

@router.post("/sandbox/reset")
async def reset_sandbox(
    request: SandboxResetRequest,
    sandbox: SandboxService = Depends(_get_sandbox_service)
):
    """Reset the sandbox portfolio to initial state ($10,000 USDT)."""
    return await sandbox.reset_portfolio(request.user_id)

@router.get("/sandbox/portfolio")
async def get_sandbox_portfolio(
    user_id: str = "default",
    sandbox: SandboxService = Depends(_get_sandbox_service)
):
    """Get the current state of the sandbox portfolio."""
    return await sandbox.get_portfolio(user_id)
