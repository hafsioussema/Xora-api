import logging
import asyncio
import json
import re
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from typing import List, Dict, Optional
from pydantic import BaseModel, Field
from motor.motor_asyncio import AsyncIOMotorDatabase
from fastapi.responses import StreamingResponse

from app.dependencies import (
    enforce_user_scope,
    get_authenticated_user_id,
    get_database,
)
from app.services.chat_agent import ChatAgentService
from app.services.message_persistence import MessagePersistenceService
from app.services.service_container import service_container
from app.services.sandbox import SandboxService
from app.repositories.chat_history_repo import ChatHistoryRepository

router = APIRouter(prefix="/api/v1", tags=["Chat & Sandbox"])
logger = logging.getLogger(__name__)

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

def _get_agent_service(request: Request) -> ChatAgentService:
    container = getattr(request.app.state, "service_container", service_container)
    if not container.is_initialized():
        raise HTTPException(status_code=503, detail="Agent service unavailable")
    return container.get_agent_service()

def _get_sandbox_service(db: AsyncIOMotorDatabase = Depends(get_database)) -> SandboxService:
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")
    return SandboxService(db)

def _get_chat_history_repo(db: AsyncIOMotorDatabase = Depends(get_database)) -> ChatHistoryRepository:
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")
    return ChatHistoryRepository(db)


def _get_message_persistence(
    history_repo: ChatHistoryRepository = Depends(_get_chat_history_repo),
) -> MessagePersistenceService:
    return MessagePersistenceService(history_repo)


@router.get("/health")
async def chat_health(request: Request):
    container = getattr(request.app.state, "service_container", service_container)
    return {
        "status": "ok",
        "agent_service_ready": container.is_initialized(),
    }

@router.post("/chat/message")
async def chat_message(
    request: ChatMessageRequest,
    agent: ChatAgentService = Depends(_get_agent_service),
    persistence: MessagePersistenceService = Depends(_get_message_persistence),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """
    Send a message to the AI Trading Agent.
    The agent can check prices, run predictions, and execute sandbox trades.
    """
    enforce_user_scope(request.user_id, auth_user_id)
    result = await agent.process_message(
        request.message,
        request.history,
        auth_user_id,
        request.session_id,
    )

    # Persist one full turn so frontend can render previous chats after refresh.
    try:
        await persistence.persist_message_turn(auth_user_id, request.message, result)
    except Exception as exc:
        logger.warning("Failed to save chat history: %s", exc)

    return result


@router.post("/chat/stream")
async def chat_stream(
    request: ChatStreamRequest,
    agent: ChatAgentService = Depends(_get_agent_service),
    persistence: MessagePersistenceService = Depends(_get_message_persistence),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """
    Stream response tokens/events as NDJSON using real Ollama streaming.
    Events: typing, token, tool_result, sources, source_details, suggestions, done, error
    """

    logger.info("chat_stream_request_started")

    async def generate():
        enforce_user_scope(request.user_id, auth_user_id)
        pending_turn_id: str | None = None
        final_response = ""

        # Emit typing immediately
        yield json.dumps({"type": "typing", "intent": "processing"}) + "\n"

        try:
            pending_turn_id = await persistence.start_stream_turn(auth_user_id, request.message)

            async for event in agent.process_message_stream(
                request.message,
                request.history,
                auth_user_id,
                request.session_id,
            ):
                event_type = event.get("type", "")

                if event_type == "token":
                    yield json.dumps(event) + "\n"
                elif event_type == "tool_result":
                    yield json.dumps(event) + "\n"
                elif event_type == "sources":
                    yield json.dumps(event) + "\n"
                elif event_type == "source_details":
                    yield json.dumps(event) + "\n"
                elif event_type == "done":
                    final_response = event.get("response", "")
                    session_id = event.get("session_id")

                    if pending_turn_id:
                        await persistence.finalize_stream_turn(
                            pending_turn_id,
                            result={"response": final_response, "engine": "ollama"},
                            assistant_response=final_response,
                            is_incomplete=False,
                            status="completed",
                        )

                    # Fire-and-forget follow-up generation (P1 fix: no longer blocks stream)
                    asyncio.ensure_future(
                        _emit_followups_background(agent, request.message, final_response)
                    )

                    yield json.dumps({"type": "suggestions", "suggestions": []}) + "\n"
                    yield json.dumps({"type": "done", "session_id": session_id}) + "\n"
                elif event_type == "error":
                    yield json.dumps(event) + "\n"
                else:
                    yield json.dumps(event) + "\n"

        except asyncio.CancelledError:
            if pending_turn_id:
                try:
                    await persistence.finalize_stream_turn(
                        pending_turn_id,
                        result={},
                        assistant_response=final_response.strip() or "Stream cancelled.",
                        is_incomplete=True,
                        status="cancelled",
                        error="stream_cancelled_by_client",
                    )
                except Exception as exc:
                    logger.warning("Failed to persist cancelled stream: %s", exc)
            raise
        except Exception as exc:
            if pending_turn_id:
                try:
                    await persistence.finalize_stream_turn(
                        pending_turn_id,
                        result={},
                        assistant_response=final_response.strip() or "Stream interrupted.",
                        is_incomplete=True,
                        status="failed",
                        error=str(exc),
                    )
                except Exception as inner_exc:
                    logger.warning("Failed to persist failed stream: %s", inner_exc)
            yield json.dumps({"type": "error", "message": str(exc)}) + "\n"

    return StreamingResponse(generate(), media_type="application/x-ndjson")


async def _emit_followups_background(agent: ChatAgentService, message: str, response_text: str):
    """Generate follow-ups in background — does NOT block the stream."""
    try:
        await _generate_follow_ups(agent, message, response_text)
    except Exception:
        pass  # Non-critical


async def _generate_follow_ups(agent: ChatAgentService, message: str, response_text: str) -> list[str]:
    system = "Generate exactly 3 concise follow-up trading questions."
    context = f"Previous Q: {message}\nResponse: {(response_text or '')[:240]}"
    try:
        text = await agent._call_ollama(system, context)
    except Exception:
        return [
            "Do you want a risk check on HBAR/USDT?",
            "Should I fetch the latest prediction first?",
            "Do you want entry and stop-loss levels?",
        ]

    lines = [ln.strip("- •\t ") for ln in (text or "").splitlines() if "?" in ln]
    questions = [q for q in lines if q]
    if len(questions) >= 3:
        return questions[:3]
    regex_questions = re.findall(r"[^.?!\n]*\?", text or "")
    merged = questions + [q.strip() for q in regex_questions if q.strip()]
    deduped: list[str] = []
    for q in merged:
        if q not in deduped:
            deduped.append(q)
    if len(deduped) >= 3:
        return deduped[:3]
    fallback = [
        "Do you want a risk check on HBAR/USDT?",
        "Should I fetch the latest prediction first?",
        "Do you want entry and stop-loss levels?",
    ]
    return (deduped + fallback)[:3]

@router.get("/chat/history")
async def get_chat_history(
    user_id: Optional[str] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=500),
    history_repo: ChatHistoryRepository = Depends(_get_chat_history_repo),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Get previous chat turns for a user."""
    enforce_user_scope(user_id, auth_user_id)
    items = await history_repo.get_history(user_id=auth_user_id, limit=limit)
    return {"user_id": auth_user_id, "count": len(items), "items": items}


@router.delete("/chat/history")
async def clear_chat_history(
    user_id: Optional[str] = Query(default=None),
    history_repo: ChatHistoryRepository = Depends(_get_chat_history_repo),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Delete all chat history for a user."""
    enforce_user_scope(user_id, auth_user_id)
    deleted = await history_repo.clear_history(user_id=auth_user_id)
    return {"user_id": auth_user_id, "deleted": deleted}


@router.get("/chat/sessions")
async def list_chat_sessions(
    user_id: Optional[str] = Query(default=None),
    agent: ChatAgentService = Depends(_get_agent_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """List persisted chat sessions for a user."""
    enforce_user_scope(user_id, auth_user_id)
    items = await agent.list_sessions(auth_user_id)
    return {"user_id": auth_user_id, "count": len(items), "items": items}


@router.post("/chat/sessions")
async def create_chat_session(
    request: CreateSessionRequest,
    agent: ChatAgentService = Depends(_get_agent_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    enforce_user_scope(request.user_id, auth_user_id)
    return await agent.create_session(auth_user_id, request.title)


@router.get("/chat/sessions/{session_id}")
async def get_chat_session(
    session_id: str,
    user_id: Optional[str] = Query(default=None),
    agent: ChatAgentService = Depends(_get_agent_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    enforce_user_scope(user_id, auth_user_id)
    return await agent.get_session(auth_user_id, session_id)


@router.patch("/chat/sessions/{session_id}")
async def rename_chat_session(
    session_id: str,
    request: RenameSessionRequest,
    agent: ChatAgentService = Depends(_get_agent_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    enforce_user_scope(request.user_id, auth_user_id)
    ok = await agent.rename_session(auth_user_id, session_id, request.title)
    if not ok:
        raise HTTPException(status_code=404, detail="Session not found")
    return {"ok": True, "session_id": session_id, "title": request.title}


@router.patch("/chat/sessions/{session_id}/pin")
async def pin_chat_session(
    session_id: str,
    request: PinSessionRequest,
    agent: ChatAgentService = Depends(_get_agent_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    enforce_user_scope(request.user_id, auth_user_id)
    ok = await agent.set_session_pinned(auth_user_id, session_id, request.pinned)
    if not ok:
        raise HTTPException(status_code=404, detail="Session not found")
    return {"ok": True, "session_id": session_id, "pinned": request.pinned}


@router.delete("/chat/sessions/{session_id}")
async def delete_chat_session(
    session_id: str,
    user_id: Optional[str] = Query(default=None),
    agent: ChatAgentService = Depends(_get_agent_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    enforce_user_scope(user_id, auth_user_id)
    ok = await agent.delete_session(auth_user_id, session_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Session not found")
    return {"ok": True, "session_id": session_id}


@router.delete("/chat/sessions/{session_id}/messages/{message_id}")
async def delete_chat_message(
    session_id: str,
    message_id: str,
    user_id: Optional[str] = Query(default=None),
    agent: ChatAgentService = Depends(_get_agent_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    enforce_user_scope(user_id, auth_user_id)
    ok = await agent.delete_message(auth_user_id, session_id, message_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Session or message not found")
    return {"ok": True, "session_id": session_id, "message_id": message_id}


@router.patch("/chat/sessions/{session_id}/messages/{message_id}")
async def update_chat_message(
    session_id: str,
    message_id: str,
    request: UpdateMessageRequest,
    agent: ChatAgentService = Depends(_get_agent_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    enforce_user_scope(request.user_id, auth_user_id)
    ok = await agent.update_message(auth_user_id, session_id, message_id, request.content)
    if not ok:
        raise HTTPException(status_code=404, detail="Session or message not found")
    return {"ok": True, "session_id": session_id, "message_id": message_id}

@router.post("/sandbox/reset")
async def reset_sandbox(
    request: SandboxResetRequest,
    sandbox: SandboxService = Depends(_get_sandbox_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Reset the sandbox portfolio to initial state ($10,000 USDT)."""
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
