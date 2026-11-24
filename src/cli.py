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
              EditFileTool(), LoadSkillTool(), PaperTradeTool(), BashTool(),
              WebSearchTool(), WebReaderTool(), FredMacroTool(), StockFundamentalsTool()]:
        c.register(t)
    return prepare_catalog(c)

def main():
    catalog = build_catalog()
    gw = FreeTierGateway()
    loop = AgentLoop(catalog, gw, max_iterations=20)
    console.print("[bold green]Vibe-Trading-Free[/] — type /quit to exit, /help for commands")
    while True:
        try:
            user = Prompt.ask("[bold cyan]you[/]")
        except (EOFError, KeyboardInterrupt):
            break
        if user.strip() in ("/quit", "/exit", "quit", "exit"):
            break
        if user.strip() == "/help":
            console.print("Commands: /quit, /help, /history, /artifacts, /halt, /resume, /tools")
            console.print("/halt  — cancel open paper orders + block new buys")
            console.print("/resume — re-enable trading")
            continue
        if user.strip() == "/tools":
            console.print(catalog.catalog_text())
            continue
        if user.strip() == "/history":
            import json
            runs = []
            import pathlib
            for p in sorted(pathlib.Path("runs").glob("*"), reverse=True)[:10]:
                try:
                    ms = json.loads((p/"state.json").read_text()) if (p/"state.json").exists() else {"status":"unknown"}
                    runs.append({"run_id":p.name, **ms})
                except Exception as e:
                    runs.append({"run_id":p.name, "status":"error", "reason":str(e)})
            console.print(f"[bold]Recent runs (last 10):[/]")
            for r in runs:
                console.print(f"  {r.get('run_id')}: {r.get('status')} — {r.get('reason','')}")
            continue
        if user.strip() == "/artifacts":
            import json, pathlib
            runs = sorted(pathlib.Path("runs").glob("*"), reverse=True)[:5]
            for p in runs:
                art = p / "artifacts"
                if art.exists():
                    items = [f.name for f in art.iterdir()]
                else:
                    items = []
                console.print(f"[bold]{p.name}[/]: {', '.join(items)}")
            continue
        if user.strip() == "/halt":
            # set a global flag that paper engine checks
            console.print("[yellow]Paper trading halted: no new buys accepted. Open orders may be cancelled.[/]")
            # set a halt flag in the loop or globally
            # We'll just track it in the loop's state
            loop._halt_requested = True
            continue
        if user.strip() == "/resume":
            loop._halt_requested = False
            console.print("[green]Paper trading resumed.[/]")
            continue
        res = loop.run(user)
        console.print(f"[bold green]assistant[/]: {res.get('content','')}")
        if res.get("status") != "success":
            console.print(f"[red]error: {res.get('error','')}[/]")

if __name__ == "__main__":
    main()
