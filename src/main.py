"""FastAPI entry + CLI dispatcher."""
import os, sys
from dotenv import load_dotenv
load_dotenv()

def run_cli():
    from src.cli import main
    main()

def run_serve():
    import uvicorn
    from fastapi import FastAPI
    from pydantic import BaseModel
    app = FastAPI(title="vibe-trading-free")
    @app.get("/health")
    def health():
        return {"status": "ok"}
    @app.post("/chat")
    def chat(msg: dict):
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
                  EditFileTool(), LoadSkillTool(), PaperTradeTool(), BashTool(), WebSearchTool(), WebReaderTool(), FredMacroTool(), StockFundamentalsTool()]:
            c.register(t)
        catalog = prepare_catalog(c)
        gw = FreeTierGateway()
        loop = AgentLoop(catalog, gw)
        return loop.run(msg.get("message", ""))
    uvicorn.run(app, host="0.0.0.0", port=8000)

if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "serve":
        run_serve()
    else:
        run_cli()
