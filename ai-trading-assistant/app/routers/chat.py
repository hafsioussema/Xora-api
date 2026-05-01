import asyncio
import json
import structlog
import re
from datetime import date, datetime
from typing import Any, Dict, List, Optional
from app.utils.async_utils import safe_fire_and_forget

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from motor.motor_asyncio import AsyncIOMotorDatabase
from pydantic import BaseModel, Field

from app.dependencies import (
    enforce_user_scope,
    get_authenticated_user_id,
    get_database,
    limiter,
)
from app.services.agent import ChatOrchestrator
from app.services.sandbox import SandboxService
from app.services.service_container import service_container
from app.core.error_envelope import build_error_detail

router = APIRouter(prefix="", tags=["Chat & Sandbox"])
logger = structlog.get_logger(__name__)


class ChatMessageRequest(BaseModel):
    message: str = Field(..., example="What is the price of HBAR?")
    history: Optional[List[Dict[str, str]]] = Field(default=None, example=[{"role": "user", "content": "Hi"}])
    user_id: Optional[str] = Field(default=None)
    session_id: Optional[str] = Field(default=None, description="Existing session id to continue conversation")


class SandboxResetRequest(BaseModel):
    user_id: Optional[str] = Field(default=None)


class CreateSessionRequest(BaseModel):
    user_id: Optional[str] = Field(default=None)
    title: Optional[str] = Field(default=None)


class RenameSessionRequest(BaseModel):
    user_id: Optional[str] = Field(default=None)
    title: str = Field(..., min_length=1, max_length=80)


class UpdateMessageRequest(BaseModel):
    user_id: Optional[str] = Field(default=None)
    content: str = Field(..., min_length=1)


class PinSessionRequest(BaseModel):
    user_id: Optional[str] = Field(default=None)
    pinned: bool = Field(default=True)


class ChatStreamRequest(BaseModel):
    message: str = Field(..., example="What is the current risk on HBAR?")
    history: Optional[List[Dict[str, str]]] = Field(default=None)
    user_id: Optional[str] = Field(default=None)
    session_id: Optional[str] = Field(default=None)


def _parse_before(before: Optional[str]) -> datetime | None:
    if not before:
        return None
    try:
        return datetime.fromisoformat(before.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=build_error_detail("CHAT_INVALID_BEFORE_CURSOR", "Invalid 'before' timestamp format"),
        ) from exc


def _json_default(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


def _to_ndjson(payload: Dict[str, Any]) -> str:
    return json.dumps(payload, default=_json_default) + "\n"


def _get_agent_service(request: Request) -> ChatOrchestrator:
    container = getattr(request.app.state, "service_container", service_container)
    if not container.is_initialized():
        raise HTTPException(
            status_code=503,
            detail=build_error_detail("CHAT_AGENT_UNAVAILABLE", "Agent service unavailable"),
        )
    return container.get_agent_service()


def _get_sandbox_service(db: AsyncIOMotorDatabase = Depends(get_database)) -> SandboxService:
    if db is None:
        raise HTTPException(
            status_code=503,
            detail=build_error_detail("SANDBOX_DB_UNAVAILABLE", "Database unavailable"),
        )
    return SandboxService(db)


@router.get("/health")
async def chat_health(request: Request):
    container = getattr(request.app.state, "service_container", service_container)
    return {
        "status": "ok",
        "agent_service_ready": container.is_initialized(),
    }


class UpdatePreferencesRequest(BaseModel):
    user_id: Optional[str] = Field(default=None)
    explanation_level: Optional[str] = Field(default=None, description="beginner or pro")


@router.get("/chat/preferences")
async def get_preferences(
    user_id: Optional[str] = None,
    db: AsyncIOMotorDatabase = Depends(get_database),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Get the authenticated user's chat preferences."""
    enforce_user_scope(user_id, auth_user_id)
    from app.repositories.user_memory_repo import UserMemoryRepository
    repo = UserMemoryRepository(db)
    profile = await repo.get_user_profile(auth_user_id)
    return {"explanation_level": profile.explanation_level}


@router.put("/chat/preferences")
async def update_preferences(
    payload: UpdatePreferencesRequest,
    db: AsyncIOMotorDatabase = Depends(get_database),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Update the authenticated user's chat preferences (e.g. explanation_level toggle)."""
    enforce_user_scope(payload.user_id, auth_user_id)
    from app.repositories.user_memory_repo import UserMemoryRepository
    repo = UserMemoryRepository(db)
    profile = await repo.get_user_profile(auth_user_id)
    if payload.explanation_level in ("beginner", "pro"):
        profile.explanation_level = payload.explanation_level
    await repo.save_user_profile(profile)
    return {"status": "ok", "explanation_level": profile.explanation_level}


@router.post("/chat/message")
@limiter.limit("10/minute")
async def chat_message(
    request: Request,
    payload: ChatMessageRequest,
    agent: ChatOrchestrator = Depends(_get_agent_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """
    Send a message to the AI Trading Agent.
    """
    enforce_user_scope(payload.user_id, auth_user_id)
    return await agent.process_message(
        payload.message,
        payload.history,
        auth_user_id,
        payload.session_id,
    )


@router.post("/chat/stream")
@limiter.limit("10/minute")
async def chat_stream(
    request: Request,
    payload: ChatStreamRequest,
    agent: ChatOrchestrator = Depends(_get_agent_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """
    Stream response tokens/events as NDJSON using Gemini streaming.
    Events: typing, token, tool_result, sources, source_details, suggestions, done, error
    """
    logger.info("chat_stream_request_started")

    async def generate():
        enforce_user_scope(payload.user_id, auth_user_id)
        final_response = ""
        final_session_id = payload.session_id

        yield _to_ndjson({"type": "typing", "intent": "processing"})

        try:
            async for event in agent.process_message_stream(
                payload.message,
                payload.history,
                auth_user_id,
                payload.session_id,
            ):
                event_type = event.get("type", "")

                if event_type == "done":
                    final_response = event.get("response", "")
                    final_session_id = event.get("session_id", final_session_id)
                    suggestions = await _generate_follow_ups(agent, payload.message, final_response)
                    yield _to_ndjson({"type": "suggestions", "suggestions": suggestions})
                    yield _to_ndjson(
                        {
                            "type": "done",
                            "session_id": final_session_id,
                            "response": final_response,
                        }
                    )
                    continue

                yield _to_ndjson(event)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            yield _to_ndjson({"type": "error", "message": str(exc)})

    return StreamingResponse(generate(), media_type="application/x-ndjson")




async def _generate_follow_ups(agent: ChatOrchestrator, message: str, response_text: str) -> list[str]:
    """Return intent-aware hardcoded follow-ups — no LLM call needed."""
    msg = (message or "").lower()
    if any(w in msg for w in ["buy", "sell", "long", "short"]):
        return [
            "What's the current risk level for HBAR?",
            "Show me my portfolio balance",
            "What's the latest prediction for HBAR?",
        ]
    if any(w in msg for w in ["risk", "safe", "danger"]):
        return [
            "What's the price of HBAR right now?",
            "Should I buy or wait?",
            "Show me the market prediction",
        ]
    if any(w in msg for w in ["portfolio", "wallet", "balance"]):
        return [
            "What's the current risk on my holdings?",
            "What's the HBAR price right now?",
            "Should I sell any positions?",
        ]
    if any(w in msg for w in ["predict", "forecast"]):
        return [
            "What's the risk level right now?",
            "Should I buy based on this prediction?",
            "Explain the current market trend",
        ]
    return [
        "What's the current price of HBAR?",
        "Show me a risk analysis",
        "What does my portfolio look like?",
    ]


@router.get("/chat/history")
async def get_chat_history(
    user_id: Optional[str] = Query(default=None),
    session_id: Optional[str] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=500),
    before: Optional[str] = Query(default=None),
    agent: ChatOrchestrator = Depends(_get_agent_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Get previous chat messages from history source."""
    enforce_user_scope(user_id, auth_user_id)
    before_dt = _parse_before(before)
    items = await agent.session_manager.get_history(
        auth_user_id,
        session_id=session_id,
        limit=limit,
        before=before_dt,
    )
    return {
        "user_id": auth_user_id,
        "session_id": session_id,
        "count": len(items),
        "limit": limit,
        "before": before_dt.isoformat() if before_dt else None,
        "items": items,
    }


@router.delete("/chat/history")
async def clear_chat_history(
    user_id: Optional[str] = Query(default=None),
    session_id: Optional[str] = Query(default=None),
    agent: ChatOrchestrator = Depends(_get_agent_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Delete chat messages from history source."""
    enforce_user_scope(user_id, auth_user_id)
    deleted = await agent.session_manager.clear_history(auth_user_id, session_id=session_id)
    return {"user_id": auth_user_id, "session_id": session_id, "deleted": deleted}


@router.get("/chat/sessions")
async def list_chat_sessions(
    user_id: Optional[str] = Query(default=None),
    agent: ChatOrchestrator = Depends(_get_agent_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """List chat sessions metadata for a user."""
    enforce_user_scope(user_id, auth_user_id)
    items = await agent.session_manager.list_sessions(auth_user_id)
    return {"user_id": auth_user_id, "count": len(items), "items": items}


@router.post("/chat/sessions")
async def create_chat_session(
    request: CreateSessionRequest,
    agent: ChatOrchestrator = Depends(_get_agent_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    enforce_user_scope(request.user_id, auth_user_id)
    return await agent.session_manager.create_session(auth_user_id, request.title)


@router.get("/chat/sessions/{session_id}")
async def get_chat_session(
    session_id: str,
    user_id: Optional[str] = Query(default=None),
    limit: int = Query(default=200, ge=1, le=500),
    before: Optional[str] = Query(default=None),
    agent: ChatOrchestrator = Depends(_get_agent_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    enforce_user_scope(user_id, auth_user_id)
    before_dt = _parse_before(before)
    return await agent.session_manager.get_session(
        auth_user_id,
        session_id,
        limit=limit,
        before=before_dt,
    )


@router.patch("/chat/sessions/{session_id}")
async def rename_chat_session(
    session_id: str,
    request: RenameSessionRequest,
    agent: ChatOrchestrator = Depends(_get_agent_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    enforce_user_scope(request.user_id, auth_user_id)
    ok = await agent.session_manager.rename_session(auth_user_id, session_id, request.title)
    if not ok:
        raise HTTPException(status_code=404, detail=build_error_detail("CHAT_SESSION_NOT_FOUND", "Session not found"))
    return {"ok": True, "session_id": session_id, "title": request.title}


@router.patch("/chat/sessions/{session_id}/pin")
async def pin_chat_session(
    session_id: str,
    request: PinSessionRequest,
    agent: ChatOrchestrator = Depends(_get_agent_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    enforce_user_scope(request.user_id, auth_user_id)
    ok = await agent.session_manager.set_session_pinned(auth_user_id, session_id, request.pinned)
    if not ok:
        raise HTTPException(status_code=404, detail=build_error_detail("CHAT_SESSION_NOT_FOUND", "Session not found"))
    return {"ok": True, "session_id": session_id, "pinned": request.pinned}


@router.delete("/chat/sessions/{session_id}")
async def delete_chat_session(
    session_id: str,
    user_id: Optional[str] = Query(default=None),
    agent: ChatOrchestrator = Depends(_get_agent_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    enforce_user_scope(user_id, auth_user_id)
    ok = await agent.session_manager.delete_session(auth_user_id, session_id)
    if not ok:
        raise HTTPException(status_code=404, detail=build_error_detail("CHAT_SESSION_NOT_FOUND", "Session not found"))
    return {"ok": True, "session_id": session_id}


@router.delete("/chat/sessions/{session_id}/messages/{message_id}")
async def delete_chat_message(
    session_id: str,
    message_id: str,
    user_id: Optional[str] = Query(default=None),
    agent: ChatOrchestrator = Depends(_get_agent_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    enforce_user_scope(user_id, auth_user_id)
    ok = await agent.session_manager.delete_message(auth_user_id, session_id, message_id)
    if not ok:
        raise HTTPException(
            status_code=404,
            detail=build_error_detail("CHAT_MESSAGE_NOT_FOUND", "Session or message not found"),
        )
    return {"ok": True, "session_id": session_id, "message_id": message_id}


@router.patch("/chat/sessions/{session_id}/messages/{message_id}")
async def update_chat_message(
    session_id: str,
    message_id: str,
    request: UpdateMessageRequest,
    agent: ChatOrchestrator = Depends(_get_agent_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    enforce_user_scope(request.user_id, auth_user_id)
    ok = await agent.session_manager.update_message(auth_user_id, session_id, message_id, request.content)
    if not ok:
        raise HTTPException(
            status_code=404,
            detail=build_error_detail("CHAT_MESSAGE_NOT_FOUND", "Session or message not found"),
        )
    return {"ok": True, "session_id": session_id, "message_id": message_id}


@router.post("/sandbox/reset")
async def reset_sandbox(
    request: SandboxResetRequest,
    sandbox: SandboxService = Depends(_get_sandbox_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Reset the sandbox portfolio to initial state."""
    enforce_user_scope(request.user_id, auth_user_id)
    return await sandbox.reset_portfolio(auth_user_id)


@router.get("/sandbox/portfolio")
async def get_sandbox_portfolio(
    user_id: Optional[str] = Query(default=None),
    sandbox: SandboxService = Depends(_get_sandbox_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Get the current state of the sandbox portfolio."""
    enforce_user_scope(user_id, auth_user_id)
    return await sandbox.get_portfolio(auth_user_id)
