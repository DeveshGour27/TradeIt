"""FastAPI entry + CLI dispatcher."""
import json
import sys
import threading
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

load_dotenv()

import uvicorn
from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from src.agent.loop import AgentLoop
from src.api_workstation import evaluate_chat_grounding, router as workstation_router
from src.cli import build_catalog
from src.providers.gateway import FreeTierGateway
from src.trading.paper_engine import PaperEngine

UI_DIR = Path(__file__).resolve().parent / "ui"

app = FastAPI(title="TradeIt")
app.include_router(workstation_router)

if UI_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(UI_DIR)), name="static")


@app.middleware("http")
async def _no_cache_ui_assets(request, call_next):
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    return response

# Global state
_halted = False
_swarm_preset = None
_swarm_target = None
_swarm_thread = None
_swarm_running = False
_swarm_events: list[dict[str, Any]] = []
_swarm_current_role: str | None = None
_swarm_completed_roles: list[str] = []
_swarm_lock = threading.Lock()


class ChatMsg(BaseModel):
    message: str
    history: list[dict[str, str]] | None = None
    max_iterations: int = 8


def _create_loop(max_iterations: int = 8) -> tuple:
    catalog = build_catalog()
    gw = FreeTierGateway()
    return catalog, AgentLoop(catalog, gw, max_iterations=max_iterations)


@app.get("/")
def serve_ui():
    index_file = UI_DIR / "index.html"
    if index_file.exists():
        return FileResponse(index_file)
    return {"service": "TradeIt", "status": "ok"}


@app.get("/health")
def health():
    catalog, _ = _create_loop()
    pe = PaperEngine()
    try:
        is_halted = bool(_halted or pe.is_halted())
    finally:
        pe.conn.close()
    return {"status": "ok", "halted": is_halted, "tools": len(catalog.tool_names)}


@app.get("/v1/models")
def list_models():
    """OpenAI-compatible model discovery endpoint for local probes/clients."""
    gw = FreeTierGateway()
    models = []
    seen = set()
    for p in gw.providers:
        if not p.api_key:
            continue
        for m in p.models:
            if m not in seen:
                seen.add(m)
                models.append({"id": m, "object": "model", "owned_by": p.name})
    if not models:
        models.append({"id": "tradeit-mock", "object": "model", "owned_by": "tradeit"})
    return {"object": "list", "data": models}


@app.post("/chat")
def chat(msg: ChatMsg):
    catalog, loop = _create_loop(max_iterations=max(1, min(msg.max_iterations, 15)))
    pe = PaperEngine()
    try:
        is_halted = bool(_halted or pe.is_halted())
    finally:
        pe.conn.close()
    if is_halted:
        return {"status": "halted", "content": "Paper trading halted. Use /resume to continue."}
    with _swarm_lock:
        is_running = _swarm_running
    if is_running:
        return {"status": "swarm_running", "content": "A swarm is currently running. Wait for it to complete."}
    res = loop.run(msg.message, history=msg.history or [])
    grounding = evaluate_chat_grounding(res.get("content", ""), res.get("run_dir"))
    return {
        "status": res.get("status"),
        "content": res.get("content"),
        "iterations": res.get("iterations"),
        "run_dir": res.get("run_dir"),
        "react_trace": res.get("react_trace", []),
        "trace": res.get("trace", []),
        "llm_usage": res.get("llm_usage", {}),
        "grounding": grounding,
    }


@app.post("/halt")
def halt():
    global _halted, _swarm_running
    _halted = True
    pe = PaperEngine()
    try:
        pe.halt()
    finally:
        pe.conn.close()
    with _swarm_lock:
        _swarm_running = False
    return {"status": "halted", "message": "Paper trading halted."}


@app.post("/resume")
def resume():
    global _halted, _swarm_running
    _halted = False
    pe = PaperEngine()
    try:
        pe.resume()
    finally:
        pe.conn.close()
    with _swarm_lock:
        _swarm_running = False
    return {"status": "resumed", "message": "Paper trading resumed and swarm(s) re-enabled."}


@app.post("/swarm")
def swarm_endpoint(payload: dict):
    global _swarm_preset, _swarm_target, _swarm_thread, _swarm_running, _swarm_events, _swarm_current_role, _swarm_completed_roles
    preset = payload.get("preset")
    target = str(payload.get("target") or "").strip() or "RELIANCE.NS"
    market = str(payload.get("market") or "IN").strip() or "IN"
    if preset not in ["bull_bear_committee", "quant_research", "risk_audit"]:
        raise HTTPException(400, "Invalid preset")
    with _swarm_lock:
        if _swarm_running:
            raise HTTPException(409, "A swarm committee is already running")
        _swarm_preset = preset
        _swarm_target = target
        _swarm_running = True
        _swarm_events = []
        _swarm_current_role = None
        _swarm_completed_roles = []

    def _on_swarm_event(ev_type: str, ev_data: dict[str, Any]) -> None:
        global _swarm_current_role
        with _swarm_lock:
            _swarm_events.append({"event": ev_type, "data": ev_data})
            if len(_swarm_events) > 80:
                del _swarm_events[:-80]
            if ev_type == "worker_start":
                _swarm_current_role = ev_data.get("role")
            elif ev_type == "worker_done":
                rn = ev_data.get("role")
                if rn and rn not in _swarm_completed_roles:
                    _swarm_completed_roles.append(rn)
                _swarm_current_role = None

    def run_swarm_in_thread():
        global _swarm_running, _swarm_current_role
        base = Path("runs") / f"swarm_{preset}"
        base.mkdir(parents=True, exist_ok=True)
        try:
            from src.swarm.runtime import run_swarm
            result = run_swarm(preset, target, market=market, max_iterations=15, event_callback=_on_swarm_event)
            (base / "result.json").write_text(json.dumps(result, default=str, indent=2))
        except Exception as e:
            (base / "result.json").write_text(json.dumps({"error": str(e)}))
        finally:
            with _swarm_lock:
                _swarm_running = False
                _swarm_current_role = None

    _swarm_thread = threading.Thread(target=run_swarm_in_thread, daemon=True)
    _swarm_thread.start()
    return {"status": "started", "preset": preset, "target": target, "message": "Swarm started in background"}


@app.get("/swarm/status")
def swarm_status():
    with _swarm_lock:
        running = _swarm_running
        preset = _swarm_preset
        target = _swarm_target
        current_role = _swarm_current_role
        completed_roles = list(_swarm_completed_roles)
        events = list(_swarm_events[-20:])
    return {
        "running": running,
        "preset": preset,
        "target": target,
        "current_role": current_role,
        "completed_roles": completed_roles,
        "events": events,
    }


@app.get("/swarm/result")
def swarm_result():
    base = Path("runs") / f"swarm_{_swarm_preset}" if _swarm_preset else Path("runs")
    result_path = base / "result.json" if base.exists() else None
    if result_path and result_path.exists():
        return json.loads(result_path.read_text())
    return {"status": "not_ready"}


@app.get("/audit-log")
def audit_log(pe: PaperEngine = Depends(lambda: PaperEngine())):
    try:
        logs = pe.get_audit_log()
        return {"audit_log": logs, "count": len(logs)}
    finally:
        pe.conn.close()


@app.get("/swarm/presets")
def swarm_presets():
    from src.swarm.runtime import PRESETS
    return {"presets": list(PRESETS.keys())}


def run_cli():
    from src.cli import main
    main()


def run_serve():
    uvicorn.run(app, host="0.0.0.0", port=8000)


def cli_entry():
    if len(sys.argv) > 1 and sys.argv[1] == "serve":
        run_serve()
    else:
        run_cli()


if __name__ == "__main__":
    cli_entry()
