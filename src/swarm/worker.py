"""Scoped AgentLoop per swarm worker role."""
import json
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.agent.loop import AgentLoop
from src.agent.tool_loading import prepare_catalog
from src.tools.base import ToolCatalog, BaseTool


class WorkerResult:
    """Result container for a single worker run."""
    def __init__(self, role_name: str):
        self.role_name = role_name
        self.content: str = ""
        self.iterations: int = 0
        self.llm_usage: Dict[str, int] = {"total_tokens": 0, "prompt_tokens": 0, "completion_tokens": 0}
        self.trace: List[Dict[str, Any]] = []
        self.success: bool = False
        self.timed_out: bool = False
        self.error: Optional[str] = None
        self.run_dir: Optional[Path] = None


def build_scoped_catalog(tool_names: List[str], extra_tools: Optional[List[BaseTool]] = None) -> ToolCatalog:
    """Build a ToolCatalog containing only the named tools."""
    from src.tools.market import MarketDataTool
    from src.tools.stock_fundamentals import StockFundamentalsTool
    from src.tools.backtest import BacktestTool
    from src.tools.fileio import ReadFileTool, WriteFileTool
    from src.tools.load_skill import LoadSkillTool
    from src.tools.paper_trade import PaperTradeTool, PaperAuditLogTool
    from src.tools.bash_tool import BashTool
    from src.tools.web_search import WebSearchTool
    from src.tools.web_reader import WebReaderTool
    from src.tools.fred_macro import FredMacroTool
    from src.tools.swarm import SwarmTool

    cat = ToolCatalog()
    all_tools = {
        "market_data": MarketDataTool(),
        "stock_fundamentals": StockFundamentalsTool(),
        "backtest": BacktestTool(),
        "read_file": ReadFileTool(),
        "write_file": WriteFileTool(),
        "load_skill": LoadSkillTool(),
        "paper_trade": PaperTradeTool(),
        "paper_audit_log": PaperAuditLogTool(),
        "bash": BashTool(),
        "web_search": WebSearchTool(),
        "web_reader": WebReaderTool(),
        "fred_macro": FredMacroTool(),
        "swarm": SwarmTool(),
    }

    for name in tool_names:
        if name in all_tools:
            cat.register(all_tools[name])

    if "load_tools" not in cat.tool_names:
        from src.agent.tool_loading import LoadToolsTool
        cat.register(LoadToolsTool(cat))

    if extra_tools:
        for t in extra_tools:
            cat.register(t)

    return prepare_catalog(cat)


def run_role(worker_id: str, role_name: str, system_prompt: str,
             tool_names: List[str], target_msg: str,
             gateway, max_iterations: int = 8,
             event_callback=None, cancel_event=None,
             base_run_dir: Optional[Path] = None,
             worker_timeout: float = 90.0) -> WorkerResult:
    """Run a single AgentLoop role with a per-worker timeout."""
    from src.core.state import RunStateStore
    from src.core.grounding import grounding_check

    catalog = build_scoped_catalog(tool_names)
    if base_run_dir is None:
        base_run_dir = RunStateStore().create_run_dir()
    worker_dir = base_run_dir / worker_id
    worker_dir.mkdir(parents=True, exist_ok=True)

    worker_cancel = threading.Event()
    loop = AgentLoop(
        catalog=catalog,
        gateway=gateway,
        max_iterations=max_iterations,
        event_callback=event_callback,
        cancel_event=worker_cancel,
    )

    result = WorkerResult(role_name)
    box: Dict[str, Any] = {}

    def _exec():
        try:
            box["res"] = loop.run(target_msg, system_prompt=system_prompt or None)
        except Exception as exc:
            box["exc"] = exc

    th = threading.Thread(target=_exec, daemon=True)
    th.start()

    deadline = time.monotonic() + worker_timeout
    try:
        while th.is_alive():
            if cancel_event is not None and cancel_event.is_set():
                worker_cancel.set()
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                worker_cancel.set()
                result.timed_out = True
                break
            th.join(timeout=min(0.2, remaining))
    except KeyboardInterrupt:
        worker_cancel.set()
        if cancel_event is not None:
            cancel_event.set()
        raise

    if th.is_alive():
        th.join(timeout=1.0)

    if result.timed_out:
        result.error = f"Worker {role_name} timed out after {worker_timeout:.0f}s"
        result.trace = loop.get_trace()
        result.iterations = getattr(loop, "_run_iteration", 0) or len([e for e in result.trace if e.get("msg_type") == "start"])
        result.llm_usage = loop.get_usage()
        result.run_dir = getattr(loop, "_run_dir", None)
        art_summary = ""
        if result.run_dir and (result.run_dir / "artifacts" / "metrics.json").exists():
            try:
                m_txt = (result.run_dir / "artifacts" / "metrics.json").read_text()[:600]
                art_summary = f"\n\n**Partial tool metrics gathered before timeout:**\n`{m_txt}`"
            except Exception:
                pass
        result.content = f"[{role_name}] Timed out after {worker_timeout:.0f}s before completing.{art_summary}"
    elif "exc" in box:
        result.error = str(box["exc"])
        result.content = f"Worker {role_name} failed with exception: {box['exc']}"
    elif "res" in box:
        res = box["res"]
        result.content = res.get("content", "")
        result.iterations = res.get("iterations", 0)
        result.llm_usage = res.get("llm_usage", {"total_tokens": 0, "prompt_tokens": 0, "completion_tokens": 0})
        result.trace = res.get("trace", [])
        result.success = res.get("status") == "success"
        if res.get("run_dir"):
            result.run_dir = Path(res["run_dir"])
        if res.get("error"):
            result.error = res.get("error")

    (worker_dir / "answer.md").write_text(result.content)
    (worker_dir / "trace.jsonl").write_text("\n".join(json.dumps(e, default=str) for e in result.trace))
    if result.llm_usage:
        (worker_dir / "usage.json").write_text(json.dumps(result.llm_usage, indent=2))

    from src.core.grounding import merge_artifact_dirs
    if result.run_dir is not None:
        merge_artifact_dirs([result.run_dir], worker_dir)

    try:
        ground = grounding_check(result.content, worker_dir)
        if ground.get("reason") != "no_artifacts" and not ground.get("verified", True):
            result.content += "\n\n[UNVERIFIED: Some numeric claims could not be verified against artifacts]"
    except Exception:
        pass

    return result


def worker_name_is_pm(worker_name: Any = False) -> bool:
    if isinstance(worker_name, str):
        return worker_name in ("pm", "pm_synthesizer", "reporter")
    return bool(not worker_name)


def save_checkpoint(run_dir: Path, worker_name: str, content: str,
                    iterations: int, llm_usage: Dict[str, int],
                    trace: List[Dict[str, Any]]) -> None:
    checkpoint = {
        "worker": worker_name,
        "content": content,
        "iterations": iterations,
        "llm_usage": llm_usage,
        "timestamp": time.time(),
        "trace": trace,
    }
    (run_dir / f"{worker_name}_checkpoint.json").write_text(json.dumps(checkpoint, indent=2))


def load_checkpoint(run_dir: Path, worker_name: str) -> Optional[Dict[str, Any]]:
    cp_path = run_dir / f"{worker_name}_checkpoint.json"
    if cp_path.exists():
        return json.loads(cp_path.read_text())
    return None
