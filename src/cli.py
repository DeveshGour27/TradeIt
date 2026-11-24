"""Interactive CLI for vibe-trading-free."""
import os, sys
from dotenv import load_dotenv
load_dotenv()
from rich.console import Console
from rich.prompt import Prompt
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

console = Console()

def build_catalog():
    c = ToolCatalog()
    for t in [MarketDataTool(), BacktestTool(), ReadFileTool(), WriteFileTool(),
              EditFileTool(), LoadSkillTool(), PaperTradeTool(), BashTool(), WebSearchTool(), WebReaderTool(), FredMacroTool(), StockFundamentalsTool()]:
        c.register(t)
    return prepare_catalog(c)

def main():
    catalog = build_catalog()
    gw = FreeTierGateway()
    loop = AgentLoop(catalog, gw)
    console.print("[bold green]Vibe-Trading-Free[/] — type /quit to exit, /help for commands")
    while True:
        try:
            user = Prompt.ask("[bold cyan]you[/]")
        except (EOFError, KeyboardInterrupt):
            break
        if user.strip() in ("/quit", "/exit", "quit", "exit"):
            break
        if user.strip() == "/help":
            console.print("Commands: /quit, /help, /tools")
            continue
        if user.strip() == "/tools":
            console.print(catalog.catalog_text())
            continue
        res = loop.run(user)
        console.print(f"[bold green]assistant[/]: {res.get('content','')}")
        if res.get("status") != "success":
            console.print(f"[red]error: {res.get('error','')}[/]")

if __name__ == "__main__":
    main()
