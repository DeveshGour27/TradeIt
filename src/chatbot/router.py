"""FastAPI router for Agentic Workstation Chatbot sessions and actions."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from src.chatbot.agent import confirm_assistant_action, run_assistant_turn
from src.chatbot.schemas import (
    AssistantConfirmRequest,
    AssistantNewThreadRequest,
    AssistantRenameRequest,
    AssistantSendRequest,
)
from src.chatbot.store import (
    create_new_assistant_thread,
    delete_assistant_thread,
    get_assistant_thread,
    list_assistant_threads,
    rename_assistant_thread,
)

router = APIRouter(prefix="/api", tags=["chatbot"])


@router.get("/chat/threads")
def api_assistant_threads(limit: int = Query(30, ge=1, le=100)) -> dict[str, Any]:
    return {"threads": list_assistant_threads(limit=limit)}


@router.post("/chat/threads")
def api_assistant_new_thread(req: AssistantNewThreadRequest) -> dict[str, Any]:
    return create_new_assistant_thread(symbol=req.symbol, period=req.period)


@router.get("/chat/threads/{session_id}")
def api_assistant_get_thread(session_id: str) -> dict[str, Any]:
    sess = get_assistant_thread(session_id)
    if not sess:
        raise HTTPException(status_code=404, detail=f"Chat thread '{session_id}' not found.")
    return sess


@router.patch("/chat/threads/{session_id}")
def api_assistant_rename_thread(session_id: str, req: AssistantRenameRequest) -> dict[str, Any]:
    sess = rename_assistant_thread(session_id, req.title)
    if not sess:
        raise HTTPException(status_code=404, detail=f"Chat thread '{session_id}' not found.")
    return {"session_id": session_id, "title": sess["title"], "threads": list_assistant_threads()}


@router.delete("/chat/threads/{session_id}")
def api_assistant_delete_thread(session_id: str) -> dict[str, Any]:
    return delete_assistant_thread(session_id)


@router.post("/chat/send")
def api_assistant_send(req: AssistantSendRequest) -> dict[str, Any]:
    try:
        return run_assistant_turn(
            session_id=req.session_id,
            message=req.message,
            symbol=req.symbol,
            period=req.period,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/chat/confirm-action")
def api_assistant_confirm(req: AssistantConfirmRequest) -> dict[str, Any]:
    try:
        return confirm_assistant_action(
            session_id=req.session_id,
            action_type=req.action_type,
            proposal_id=req.proposal_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
