"""Shared workstation file/JSON/CSV helpers, run inspection, and grounding utilities."""
from __future__ import annotations

import csv
import json
import math
import sys
from pathlib import Path
from typing import Any

from src.core.grounding import grounding_check
from src.core.state import RunStateStore

RUNS_DIR = Path("runs")


def _ws_override(name: str, default: Any) -> Any:
    """Resolve runtime overrides patched onto compatibility facade `src.api_workstation`."""
    ws_mod = sys.modules.get("src.api_workstation")
    if ws_mod is not None and hasattr(ws_mod, name):
        return getattr(ws_mod, name)
    return default


def _read_json_safe(path: Path) -> Any:
    try:
        return json.loads(path.read_text())
    except Exception:
        return None


def _read_csv_safe(path: Path, limit: int = 1000) -> list[dict[str, str]]:
    try:
        with path.open("r", newline="") as f:
            reader = csv.DictReader(f)
            rows: list[dict[str, str]] = []
            for idx, row in enumerate(reader):
                if idx >= limit:
                    break
                rows.append(dict(row))
            return rows
    except Exception:
        return []


def _read_jsonl_safe(path: Path, limit: int = 200) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    try:
        for line in path.read_text().splitlines()[:limit]:
            line = line.strip()
            if not line:
                continue
            try:
                parsed = json.loads(line)
                if isinstance(parsed, dict):
                    items.append(parsed)
            except Exception:
                continue
    except Exception:
        pass
    return items


def _is_finite(val: Any) -> bool:
    try:
        return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))
    except Exception:
        return False


def inspect_run_dir(run_path: Path) -> dict[str, Any]:
    """Read structured artifacts from a single runs/<run_id> directory."""
    req = _read_json_safe(run_path / "req.json") or {}
    state = _read_json_safe(run_path / "state.json") or {}
    manifest = _read_json_safe(run_path / "run_manifest.json") or {}
    swarm_manifest = _read_json_safe(run_path / "swarm_manifest.json") or {}
    execution = _read_json_safe(run_path / "execution.json")
    grounding_rep = _read_json_safe(run_path / "grounding_report.json")
    metrics = _read_json_safe(run_path / "metrics.json") or _read_json_safe(run_path / "artifacts" / "metrics.json")
    equity = _read_csv_safe(run_path / "equity.csv") or _read_csv_safe(run_path / "artifacts" / "equity.csv")
    trades = _read_csv_safe(run_path / "trades.csv") or _read_csv_safe(run_path / "artifacts" / "trades.csv")
    trace = _read_jsonl_safe(run_path / "trace.jsonl")

    checkpoints: dict[str, Any] = {}
    for cp in sorted(run_path.glob("*_checkpoint.json")):
        role_name = cp.name.replace("_checkpoint.json", "")
        cp_data = _read_json_safe(cp)
        if isinstance(cp_data, dict):
            checkpoints[role_name] = cp_data

    answer_md = ""
    if (run_path / "answer.md").exists():
        answer_md = (run_path / "answer.md").read_text()
    elif (run_path / "final_report.md").exists():
        answer_md = (run_path / "final_report.md").read_text()

    strategy_code = ""
    if (run_path / "code" / "strategy.py").exists():
        strategy_code = (run_path / "code" / "strategy.py").read_text()

    kind = "agent"
    if swarm_manifest or checkpoints:
        kind = "swarm"
    elif not execution and (metrics or equity or trades or strategy_code):
        kind = "backtest"

    if isinstance(metrics, dict) and (equity or trades):
        enriched = dict(metrics)
        if equity and "total_return_pct" not in enriched:
            try:
                eq_vals = [float(r["equity"]) for r in equity if r.get("equity") not in (None, "")]
                if len(eq_vals) >= 2 and eq_vals[0] > 0:
                    enriched["total_return_pct"] = round((eq_vals[-1] / eq_vals[0] - 1.0) * 100.0, 2)
                    peak = eq_vals[0]
                    max_dd = 0.0
                    for v in eq_vals:
                        if v > peak:
                            peak = v
                        dd = (peak - v) / peak * 100.0 if peak > 0 else 0.0
                        if dd > max_dd:
                            max_dd = dd
                    enriched.setdefault("max_drawdown_pct", round(max_dd, 2))
            except Exception:
                pass
        if trades and "total_fees_inr" not in enriched:
            try:
                fee_sum = sum(float(t.get("fees") or 0.0) for t in trades)
                enriched["total_fees_inr"] = round(fee_sum, 2)
            except Exception:
                pass
        metrics = enriched

    return {
        "run_id": run_path.name,
        "kind": kind,
        "execution": execution,
        "status": state.get("status") or swarm_manifest.get("status") or "unknown",
        "timestamp": manifest.get("timestamp") or swarm_manifest.get("completed") or run_path.stat().st_mtime,
        "req": req,
        "state": state,
        "manifest": manifest,
        "swarm_manifest": swarm_manifest,
        "grounding_report": grounding_rep,
        "metrics": metrics,
        "equity": equity,
        "trades": trades,
        "trace": trace,
        "checkpoints": checkpoints,
        "answer_md": answer_md,
        "strategy_code": strategy_code,
    }


def _count_saved_runs() -> int:
    """Count persisted run directories inside RUNS_DIR."""
    runs_dir = Path(_ws_override("RUNS_DIR", RUNS_DIR))
    if not runs_dir.exists():
        return 0
    return sum(1 for p in runs_dir.iterdir() if p.is_dir())


def evaluate_chat_grounding(content: str, run_dir_str: str | None) -> dict[str, Any]:
    """Run grounding check on an AgentLoop output directory if present."""
    if not run_dir_str:
        return {"verified": False, "reason": "no_run_dir", "mismatches": []}
    rd = Path(run_dir_str)
    if not rd.exists():
        return {"verified": False, "reason": "no_run_dir", "mismatches": []}
    return grounding_check(content, rd)


def ensure_state_store() -> RunStateStore:
    return RunStateStore()
