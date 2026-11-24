"""Interactive CLI for vibe-trading-free."""
import os, sys, json, threading
from dotenv import load_dotenv
load_dotenv()
from rich.console import Console
from rich.prompt import Prompt
from pathlib import Path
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
from src.tools.swarm import SwarmTool
from src.agent.tool_loading import prepare_catalog
from src.agent.loop import AgentLoop
from src.providers.gateway import FreeTierGateway
from src.swarm.runtime import SwarmRuntime, PRESETS
import shutil

console = Console()

def build_catalog():
    c = ToolCatalog()
    for t in [MarketDataTool(), BacktestTool(), ReadFileTool(), WriteFileTool(),
              EditFileTool(), LoadSkillTool(), PaperTradeTool(), BashTool(),
              WebSearchTool(), WebReaderTool(), FredMacroTool(), StockFundamentalsTool(),
              SwarmTool()]:
        c.register(t)
    return prepare_catalog(c)

def main():
    catalog = build_catalog()
    gw = FreeTierGateway()
    loop = AgentLoop(catalog, gw, max_iterations=20)
    console.print("[bold green]Vibe-Trading-Free[/] — type /quit to exit, /help for commands")

    # Swarm state
    swarm_running = threading.Event()
    swarm_thread = None
    current_preset = None
    current_target = None

    def run_swarm_in_thread(preset, target):
        nonlocal swarm_thread, swarm_running, current_preset, current_target
        def go():
            try:
                result = SwarmRuntime(preset, target, market="IN", max_iterations=15).start()
                console.print(f"\n[bold green]Swarm complete:[/] {json.dumps(result.get('verdict',''), indent=2)[:200]}")
            except Exception as e:
                console.print(f"\n[red]Swarm error:[/] {e}")
            finally:
                swarm_running.clear()
                swarm_thread = None
                current_preset = None
                current_target = None
        swarm_running.set()
        swarm_thread = threading.Thread(target=go, daemon=True)
        swarm_thread.start()

    while True:
        try:
            user = Prompt.ask("[bold cyan]you[/]")
        except (EOFError, KeyboardInterrupt):
            # cancel any running swarm
            swarm_running.set()
            if swarm_thread and swarm_thread.is_alive():
                swarm_thread.join(timeout=3)
            break
        if user.strip() in ("/quit", "/exit", "quit", "exit"):
            # cancel any running swarm
            swarm_running.set()
            if swarm_thread and swarm_thread.is_alive():
                swarm_thread.join(timeout=3)
            break
        if user.strip() == "/help":
            console.print("Commands: /quit, /help, /history, /artifacts, /halt, /resume, /tools, /swarm")
            console.print("/swarm <preset> <target> - Run a swarm committee")
            console.print("  presets: bull_bear_committee, quant_research, risk_audit")
            continue
        if user.strip() == "/tools":
            console.print(catalog.catalog_text())
            continue
        if user.strip() == "/history":
            import json, pathlib
            runs = []
            for p in sorted(Path("runs").glob("*"), reverse=True)[:10]:
                try:
                    ms = json.loads((p/"state.json").read_text()) if (p/"state.json").exists() else {"status":"unknown"}
                    runs.append({"run_id":p.name, **ms})
                except Exception as e:
                    runs.append({"run_id":p.name, "status":"error", "reason":str(e)})
            console.print("[bold]Recent runs (last 10):[/]")
            for r in runs:
                console.print(f"  {r.get('run_id')}: {r.get('status')} — {r.get('reason','')}")
            continue
        if user.strip() == "/artifacts":
            import json, pathlib
            runs = sorted(Path("runs").glob("*"), reverse=True)[:5]
            for p in runs:
                art = p / "artifacts"
                if art.exists():
                    items = [f.name for f in art.iterdir()]
                else:
                    items = []
                console.print(f"[bold]{p.name}[/]: {', '.join(items)}")
            continue
        if user.strip() == "/halt":
            loop.cancel()  # sets _cancel flag
            console.print("[yellow]AgentLoop halt requested.[/]")
            continue
        if user.strip() == "/resume":
            # Reset the cancel flag — resume is a new start
            # Note: we can't truly "un-cancel" easily, so we just note it
            console.print("[green]To resume, start a new command.[/]")
            continue
        if user.strip().startswith("/swarm "):
            parts = user.strip().split(None, 2)
            if len(parts) < 3:
                console.print("Usage: /swarm <preset> <target>")
                continue
            preset, target = parts[1], parts[2]
            if preset not in PRESETS:
                console.print(f"Unknown preset. Available: {list(PRESETS.keys())}")
                continue
            # Cancel any existing swarm
            swarm_running.set()
            if swarm_thread and swarm_thread.is_alive():
                swarm_running.set()
                swarm_thread.join(timeout=3)
            # Clean previous run dirs for this preset
            base = Path("runs") / f"swarm_{preset}"
            if base.exists():
                shutil.rmtree(base)
            swarm_thread = threading.Thread(target=run_swarm_in_thread, args=(preset, target), daemon=True)
            swarm_thread.start()
            console.print(f"[green]Swarm '{preset}' started for target='{target}'.[/]")
            # Live display of role progress
            with Live(console=console, refresh_per_second=4) as live:
                while swarm_running.is_set():
                    # Check for role reports
                    time.sleep(0.5)
                    # Check if thread died
                    if swarm_thread and not swarm_thread.is_alive():
                        swarm_running.clear()
                        break
            continue

        res = loop.run(user)
        console.print(f"[bold green]assistant[/]: {res.get('content','')}")
        if res.get("status") != "success":
            console.print(f"[red]error: {res.get('error','')}[/]")
        if res.get("status") == "failed" and res.get("llm_usage"):
            console.print(f"[dim]LLM usage: {res.get('llm_usage')}[/]")

if __name__ == "__main__":
    main()