"""FastAPI router for Agentic Workstation Chatbot sessions and actions."""
from __future__ import annotations

from typing import Any
import threading

from fastapi import APIRouter, HTTPException, Query

from src.chatbot.hypotheses import hypothesis_turn, is_hypothesis
from src.chatbot.strategy_lab import LabRequest, lab_turn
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


_progress: dict[str, dict] = {}
_progress_lock = threading.Lock()


@router.get("/chat/progress/{progress_id}")
def progress(progress_id: str):
    with _progress_lock:
        return dict(_progress.get(progress_id, {}))


@router.post("/chat/send")
def api_assistant_send(req: AssistantSendRequest) -> dict[str, Any]:
    key = req.progress_id

    def update(event, data):
        if key:
            with _progress_lock:
                snapshot = _progress.setdefault(key, {})
                snapshot["phase"] = event
                if "iter" in data:
                    snapshot["iteration"] = data["iter"]
                if "steps" in data:
                    snapshot["steps"] = data["steps"]
                if "remaining" in data:
                    snapshot["remaining"] = data["remaining"]
                if "tools" in data:
                    snapshot["tools"] = data["tools"]

    try:
        if req.portfolio_mode or is_hypothesis(req.message):
            return hypothesis_turn(req.session_id, req.message)
        return run_assistant_turn(
            progress=update,
            session_id=req.session_id,
            message=req.message,
            symbol=req.symbol,
            period=req.period,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    finally:
        if key:
            with _progress_lock:
                _progress.pop(key, None)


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


@router.get("/evaluation/agent")
def agent_evaluation():
    from src.agent.evaluation import aggregate
    from src.chatbot.store import recent_executions
    return aggregate(recent_executions())


@router.post("/evaluation/agent/benchmark")
def agent_benchmark():
    from src.agent.evaluation import benchmark
    return benchmark()


@router.post("/chat/strategy-lab")
def strategy_lab(req: LabRequest):
    try:
        return lab_turn(req)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
