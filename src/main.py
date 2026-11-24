"""FastAPI entry + CLI dispatcher."""
import os, sys
from dotenv import load_dotenv
load_dotenv()
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel

app = FastAPI(title="vibe-trading-free")

# Global state for halt/resume
_halted = False

class ChatMsg(BaseModel):
    message: str

@app.get("/health")
def health():
    return {"status": "ok", "halted": _halted}

@app.post("/chat")
def chat(msg: ChatMsg):
    global _halted
    from src.tools.base import ToolCatalog
    from src.tools.market import MarketDataTool
    from src.tools.backtest import BacktestTool
    from src.tools.fileio import ReadFileTool, WriteFileTool, EditFileTool
    from src.tools.load_skill import LoadSkillTool
    from src.tools.paper_trade import PaperTradeTool
    from src.tools.bash_tool import BashTool
    from src.tools.web_search import WebSearchTool
    from src.tools.web_reader import WebReaderTool
    from src.tools.fred_macro import FredMacroTool
    from src.tools.stock_fundamentals import StockFundamentalsTool
    from src.agent.tool_loading import prepare_catalog
    from src.agent.loop import AgentLoop
    from src.providers.gateway import FreeTierGateway
    c = ToolCatalog()
    for t in [MarketDataTool(), BacktestTool(), ReadFileTool(), WriteFileTool(),
              EditFileTool(), LoadSkillTool(), PaperTradeTool(), BashTool(),
              WebSearchTool(), WebReaderTool(), FredMacroTool(), StockFundamentalsTool()]:
        c.register(t)
    catalog = prepare_catalog(c)
    gw = FreeTierGateway()
    loop = AgentLoop(catalog, gw)
    # check halt before running
    if loop._halt_requested or _halted:
        return {"status": "halted", "content": "Paper trading halted. Use /resume to continue."}
    res = loop.run(msg.message)
    return {"status": res.get("status"), "content": res.get("content"), "iterations": res.get("iterations")}

@app.post("/halt")
def halt():
    global _halted
    _halted = True
    return {"status": "halted", "message": "Paper trading halted. No new buys accepted."}

@app.post("/resume")
def resume():
    global _halted
    _halted = False
    return {"status": "resumed", "message": "Paper trading resumed."}

def run_cli():
    import subprocess
    subprocess.run([sys.executable, "-m", "src.cli"])

def run_serve():
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "serve":
        run_serve()
    else:
        run_cli()
