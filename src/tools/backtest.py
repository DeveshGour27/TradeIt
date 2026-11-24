"""Backtest tool: runs generated code in AST-scrubbed sandbox."""
import json
from src.tools.base import BaseTool
from src.core.sandbox import run_sandbox, scrub
from src.core.state import RunStateStore
from pathlib import Path

class BacktestTool(BaseTool):
    name = "backtest"
    description = "Run a Python backtest script in a sandboxed subprocess. Outputs trades.csv, equity.csv, metrics.json."
    parameters = {"type": "object", "properties": {"code": {"type": "string"}, "timeout": {"type": "integer"}}, "required": ["code"]}
    readonly = False
    def execute(self, code="", timeout=120, **kw):
        violations = scrub(code)
        if violations:
            return json.dumps({"status": "blocked", "violations": violations})
        store = RunStateStore()
        run_dir = store.create_run_dir()
        (run_dir / "code" / "strategy.py").write_text(code)
        result = run_sandbox(code, timeout=timeout, workdir=str(run_dir))
        store.save_request(run_dir, "backtest", {"timeout": timeout})
        if result["status"] == "ok":
            store.mark_success(run_dir)
        else:
            store.mark_failure(run_dir, result.get("stderr", result["status"]))
        result["run_dir"] = str(run_dir)
        return json.dumps(result, default=str)
