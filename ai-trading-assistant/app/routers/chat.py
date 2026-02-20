import logging
from fastapi import APIRouter, Depends, HTTPException, Query
from typing import List, Dict, Optional
from pydantic import BaseModel, Field
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.dependencies import get_database
from app.services.chat_agent import ChatAgentService
from app.services.sandbox import SandboxService
from app.repositories.chat_history_repo import ChatHistoryRepository

router = APIRouter(prefix="/api/v1", tags=["Chat & Sandbox"])
logger = logging.getLogger(__name__)

class ChatMessageRequest(BaseModel):
    message: str = Field(..., example="What is the price of HBAR?")
    history: Optional[List[Dict[str, str]]] = Field(default=None, example=[{"role": "user", "content": "Hi"}])
    user_id: str = Field(default="default")
    session_id: Optional[str] = Field(default=None, description="Existing session id to continue conversation")

class SandboxResetRequest(BaseModel):
    user_id: str = Field(default="default")


class CreateSessionRequest(BaseModel):
    user_id: str = Field(default="default")
    title: Optional[str] = Field(default=None)


class RenameSessionRequest(BaseModel):
    user_id: str = Field(default="default")
    title: str = Field(..., min_length=1, max_length=80)


class UpdateMessageRequest(BaseModel):
    user_id: str = Field(default="default")
    content: str = Field(..., min_length=1)


class PinSessionRequest(BaseModel):
    user_id: str = Field(default="default")
    pinned: bool = Field(default=True)

def _get_agent_service(db: AsyncIOMotorDatabase = Depends(get_database)) -> ChatAgentService:
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")
    return ChatAgentService(db)

def _get_sandbox_service(db: AsyncIOMotorDatabase = Depends(get_database)) -> SandboxService:
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")
    return SandboxService(db)

def _get_chat_history_repo(db: AsyncIOMotorDatabase = Depends(get_database)) -> ChatHistoryRepository:
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")
    return ChatHistoryRepository(db)

@router.post("/chat/message")
async def chat_message(
    request: ChatMessageRequest,
    agent: ChatAgentService = Depends(_get_agent_service),
    history_repo: ChatHistoryRepository = Depends(_get_chat_history_repo),
):
    """
    Send a message to the AI Trading Agent.
    The agent can check prices, run predictions, and execute sandbox trades.
    """
    result = await agent.process_message(
        request.message,
        request.history,
        request.user_id,
        request.session_id,
    )

    # Persist one full turn so frontend can render previous chats after refresh.
    try:
        await history_repo.save_turn(
            user_id=request.user_id,
            user_message=request.message,
            assistant_response=result.get("response", ""),
            engine=result.get("engine"),
            tool=result.get("tool"),
            tool_output=result.get("tool_output"),
            thought=result.get("thought"),
            confidence=result.get("confidence"),
            sources=result.get("sources"),
            has_data=result.get("has_data"),
        )
    except Exception as exc:
        logger.warning("Failed to save chat history: %s", exc)

    return result

@router.get("/chat/history")
async def get_chat_history(
    user_id: str = Query(default="default"),
    limit: int = Query(default=50, ge=1, le=500),
    history_repo: ChatHistoryRepository = Depends(_get_chat_history_repo),
):
    """Get previous chat turns for a user."""
    items = await history_repo.get_history(user_id=user_id, limit=limit)
    return {"user_id": user_id, "count": len(items), "items": items}


@router.delete("/chat/history")
async def clear_chat_history(
    user_id: str = Query(default="default"),
    history_repo: ChatHistoryRepository = Depends(_get_chat_history_repo),
):
    """Delete all chat history for a user."""
    deleted = await history_repo.clear_history(user_id=user_id)
    return {"user_id": user_id, "deleted": deleted}


@router.get("/chat/sessions")
async def list_chat_sessions(
    user_id: str = Query(default="default"),
    agent: ChatAgentService = Depends(_get_agent_service),
):
    """List persisted chat sessions for a user."""
    items = await agent.list_sessions(user_id)
    return {"user_id": user_id, "count": len(items), "items": items}


@router.post("/chat/sessions")
async def create_chat_session(
    request: CreateSessionRequest,
    agent: ChatAgentService = Depends(_get_agent_service),
):
    return await agent.create_session(request.user_id, request.title)


@router.get("/chat/sessions/{session_id}")
async def get_chat_session(
    session_id: str,
    user_id: str = Query(default="default"),
    agent: ChatAgentService = Depends(_get_agent_service),
):
    return await agent.get_session(user_id, session_id)


@router.patch("/chat/sessions/{session_id}")
async def rename_chat_session(
    session_id: str,
    request: RenameSessionRequest,
    agent: ChatAgentService = Depends(_get_agent_service),
):
    ok = await agent.rename_session(request.user_id, session_id, request.title)
    if not ok:
        raise HTTPException(status_code=404, detail="Session not found")
    return {"ok": True, "session_id": session_id, "title": request.title}


@router.patch("/chat/sessions/{session_id}/pin")
async def pin_chat_session(
    session_id: str,
    request: PinSessionRequest,
    agent: ChatAgentService = Depends(_get_agent_service),
):
    ok = await agent.set_session_pinned(request.user_id, session_id, request.pinned)
    if not ok:
        raise HTTPException(status_code=404, detail="Session not found")
    return {"ok": True, "session_id": session_id, "pinned": request.pinned}


@router.delete("/chat/sessions/{session_id}")
async def delete_chat_session(
    session_id: str,
    user_id: str = Query(default="default"),
    agent: ChatAgentService = Depends(_get_agent_service),
):
    ok = await agent.delete_session(user_id, session_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Session not found")
    return {"ok": True, "session_id": session_id}


@router.delete("/chat/sessions/{session_id}/messages/{message_id}")
async def delete_chat_message(
    session_id: str,
    message_id: str,
    user_id: str = Query(default="default"),
    agent: ChatAgentService = Depends(_get_agent_service),
):
    ok = await agent.delete_message(user_id, session_id, message_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Session or message not found")
    return {"ok": True, "session_id": session_id, "message_id": message_id}


@router.patch("/chat/sessions/{session_id}/messages/{message_id}")
async def update_chat_message(
    session_id: str,
    message_id: str,
    request: UpdateMessageRequest,
    agent: ChatAgentService = Depends(_get_agent_service),
):
    ok = await agent.update_message(request.user_id, session_id, message_id, request.content)
    if not ok:
        raise HTTPException(status_code=404, detail="Session or message not found")
    return {"ok": True, "session_id": session_id, "message_id": message_id}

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
