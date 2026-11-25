"""FastAPI entry + CLI dispatcher."""
import os, sys, json, threading
from dotenv import load_dotenv
load_dotenv()
from pathlib import Path
from fastapi import FastAPI, HTTPException, Depends
from pydantic import BaseModel
import uvicorn

# Imports for tool registration
from src.tools.market import MarketDataTool
from src.tools.backtest import BacktestTool
from src.tools.fileio import ReadFileTool, WriteFileTool, EditFileTool
from src.tools.load_skill import LoadSkillTool
from src.tools.paper_trade import PaperTradeTool, PaperAuditLogTool
from src.tools.bash_tool import BashTool
from src.tools.web_search import WebSearchTool
from src.tools.web_reader import WebReaderTool
from src.tools.fred_macro import FredMacroTool
from src.tools.stock_fundamentals import StockFundamentalsTool
from src.tools.swarm import SwarmTool
from src.trading.paper_engine import PaperEngine
from src.agent.tool_loading import prepare_catalog

app = FastAPI(title="TradeIt")

# Global state
_halted = False
_swarm_preset = None
_swarm_target = None
_swarm_thread = None
_swarm_running = False
_swarm_lock = threading.Lock()

class ChatMsg(BaseModel):
    message: str

@app.get("/health")
def health():
    from src.tools.base import ToolCatalog
    from src.agent.loop import AgentLoop
    from src.providers.gateway import FreeTierGateway
    c = ToolCatalog()
    for t in [MarketDataTool(), BacktestTool(), ReadFileTool(), WriteFileTool(),
              EditFileTool(), LoadSkillTool(), PaperTradeTool(), PaperAuditLogTool(), BashTool(),
              WebSearchTool(), WebReaderTool(), FredMacroTool(), StockFundamentalsTool(),
              SwarmTool()]:
        c.register(t)
    catalog = prepare_catalog(c)
    from src.agent.loop import AgentLoop
    from src.providers.gateway import FreeTierGateway
    gw = FreeTierGateway()
    loop = AgentLoop(catalog, gw)
    return {"status": "ok", "halted": _halted, "tools": len(catalog.tool_names)}

@app.post("/chat")
def chat(msg: ChatMsg):
    global _halted
    from src.tools.base import ToolCatalog
    from src.tools.market import MarketDataTool
    from src.tools.backtest import BacktestTool
    from src.tools.fileio import ReadFileTool, WriteFileTool, EditFileTool
    from src.tools.load_skill import LoadSkillTool
    from src.tools.paper_trade import PaperTradeTool, PaperAuditLogTool
    from src.tools.bash_tool import BashTool
    from src.tools.web_search import WebSearchTool
    from src.tools.web_reader import WebReaderTool
    from src.tools.fred_macro import FredMacroTool
    from src.tools.stock_fundamentals import StockFundamentalsTool
    from src.tools.swarm import SwarmTool
    from src.agent.tool_loading import prepare_catalog
    from src.agent.loop import AgentLoop
    from src.providers.gateway import FreeTierGateway
    c = ToolCatalog()
    for t in [MarketDataTool(), BacktestTool(), ReadFileTool(), WriteFileTool(),
              EditFileTool(), LoadSkillTool(), PaperTradeTool(), PaperAuditLogTool(), BashTool(),
              WebSearchTool(), WebReaderTool(), FredMacroTool(), StockFundamentalsTool(),
              SwarmTool()]:
        c.register(t)
    catalog = prepare_catalog(c)
    gw = FreeTierGateway()
    loop = AgentLoop(catalog, gw)
    # check halt before running
    if _halted:
        return {"status": "halted", "content": "Paper trading halted. Use /resume to continue."}
    # Check if swarm is running
    with _swarm_lock:
        is_running = _swarm_running
    if is_running:
        return {"status": "swarm_running", "content": "A swarm is currently running. Wait for it to complete."}
    res = loop.run(msg.message)
    return {"status": res.get("status"), "content": res.get("content"), "iterations": res.get("iterations")}

@app.post("/halt")
def halt():
    global _halted
    _halted = True
    with _swarm_lock:
        global _swarm_running
        _swarm_running = False
    return {"status": "halted", "message": "Paper trading halted."}

@app.post("/resume")
def resume():
    global _halted
    _halted = False
    with _swarm_lock:
        global _swarm_running
        _swarm_running = False
    return {"status": "resumed", "message": "Paper trading resumed and swarm(s) re-enabled."}

@app.post("/swarm")
def swarm_endpoint(payload: dict):
    global _swarm_preset, _swarm_target, _swarm_thread, _swarm_running
    preset = payload.get("preset")
    target = payload.get("target")
    market = payload.get("market", "IN")
    if preset not in ["bull_bear_committee", "quant_research", "risk_audit"]:
        raise HTTPException(400, "Invalid preset")
    with _swarm_lock:
        # if already running, stop it first
        _swarm_running = False
        if _swarm_thread and _swarm_thread.is_alive():
            pass  # signal cancel via shared flag
        _swarm_preset = preset
        _swarm_target = target
        _swarm_running = True
    def run_swarm_in_thread():
        try:
            from src.swarm.runtime import run_swarm
            result = run_swarm(preset, target, market=market, max_iterations=15)
            import json, pathlib
            base = Path("runs") / f"swarm_{preset}"
            base.mkdir(parents=True, exist_ok=True)
            (base / "result.json").write_text(json.dumps(result, default=str, indent=2))
        except Exception as e:
            base = Path("runs") / f"swarm_{preset}"
            base.mkdir(parents=True, exist_ok=True)
            (base / "result.json").write_text(json.dumps({"error": str(e)}))
        with _swarm_lock:
            _swarm_running = False
    _swarm_thread = threading.Thread(target=run_swarm_in_thread, daemon=True)
    _swarm_thread.start()
    return {"status": "started", "preset": preset, "target": target, "message": "Swarm started in background"}

@app.get("/swarm/status")
def swarm_status():
    with _swarm_lock:
        running = _swarm_running
        preset = _swarm_preset
        target = _swarm_target
    return {"running": running, "preset": preset, "target": target}

@app.get("/swarm/result")
def swarm_result():
    import json
    base = Path("runs") / f"swarm_{_swarm_preset}" if _swarm_preset else Path("runs")
    result_path = base / "result.json" if base.exists() else None
    if result_path and result_path.exists():
        return json.loads(result_path.read_text())
    return {"status": "not_ready"}

@app.get("/audit-log")
def audit_log(pe: PaperEngine = Depends(lambda: PaperEngine())):
    import json
    logs = pe.get_audit_log()
    return {"audit_log": logs, "count": len(logs)}

@app.get("/swarm/presets")
def swarm_presets():
    from src.swarm.runtime import PRESETS
    return {"presets": list(PRESETS.keys())}

def run_cli():
    from src.cli import main
    main()

def run_serve():
    uvicorn.run(app, host="0.0.0.0", port=8000)

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "serve":
        run_serve()
    else:
        run_cli()