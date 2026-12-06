"""Backtesting execution, run artifacts inspection & Swarm preset/history endpoints."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query

from src.swarm.runtime import PRESETS
from src.tools.backtest import BacktestTool
from src.tools.market import normalize_period
from src.trading.indian_fees import normalize_product
from src.trading.strategy_builder import get_all_strategy_descriptions, load_custom_strategies
from src.trading.ticker import normalize as normalize_ticker
from src.workstation.backtest_builder import _build_sandbox_backtest_code
from src.workstation.market_service import fetch_market_payload
from src.workstation.schemas import BacktestRunRequest
from src.workstation.utils import RUNS_DIR, _ws_override, inspect_run_dir

router = APIRouter()


@router.post("/backtest")
def run_backtest_endpoint(req: BacktestRunRequest) -> dict[str, Any]:
    """Execute a strategy backtest inside the AST-scrubbed sandbox and return artifacts."""
    strategy = req.strategy.strip().lower()
    all_strats = get_all_strategy_descriptions()
    if strategy not in all_strats:
        raise HTTPException(status_code=400, detail=f"Unknown strategy '{strategy}'")
    custom_spec = load_custom_strategies().get(strategy)
    rule_spec = custom_spec.get("rules") if isinstance(custom_spec, dict) else None
    try:
        sym = normalize_ticker(req.symbol)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    period = normalize_period(req.period)
    product = normalize_product(req.product)

    fetch_fn = _ws_override("fetch_market_payload", fetch_market_payload)
    market_payload = fetch_fn(sym, period=period, interval="1d")
    fallback_bars = market_payload.get("bars", []) if isinstance(market_payload, dict) else []
    fallback_source = str(market_payload.get("source") or "cached_bars")

    code = _build_sandbox_backtest_code(
        strategy,
        sym,
        period,
        product,
        req.capital,
        req.qty,
        fallback_bars,
        fallback_source=fallback_source,
        auto_size=req.auto_size,
        rule_spec=rule_spec,
    )
    res = json.loads(BacktestTool().execute(code=code, timeout=60))
    run_dir = Path(res["run_dir"]) if res.get("run_dir") else None
    detail = inspect_run_dir(run_dir) if run_dir and run_dir.exists() else {}
    return {
        "status": res.get("status"),
        "returncode": res.get("returncode"),
        "stdout": res.get("stdout", ""),
        "stderr": res.get("stderr", ""),
        "run_id": run_dir.name if run_dir else None,
        "run": detail,
    }


@router.get("/runs")
def list_runs(kind: str | None = Query(default=None), limit: int = Query(default=25, ge=1, le=100)) -> dict[str, Any]:
    """List recent runs from runs/ with summary metadata and artifacts presence."""
    runs_dir = Path(_ws_override("RUNS_DIR", RUNS_DIR))
    if not runs_dir.exists():
        return {"runs": [], "strategies": get_all_strategy_descriptions()}

    entries: list[dict[str, Any]] = []
    dirs = [p for p in runs_dir.iterdir() if p.is_dir()]
    dirs.sort(key=lambda p: p.stat().st_mtime, reverse=True)

    for p in dirs:
        if len(entries) >= limit:
            break
        info = inspect_run_dir(p)
        if kind and info["kind"] != kind:
            continue
        entries.append({
            "run_id": info["run_id"],
            "kind": info["kind"],
            "status": info["status"],
            "timestamp": info["timestamp"],
            "prompt": (info["req"] or {}).get("prompt", ""),
            "metrics": info["metrics"],
            "has_equity": bool(info["equity"]),
            "has_trades": bool(info["trades"]),
            "swarm_preset": (info["swarm_manifest"] or {}).get("preset"),
            "swarm_target": (info["swarm_manifest"] or {}).get("target"),
            "verdict": (info["swarm_manifest"] or {}).get("verdict"),
            "grounding_verified": (info["grounding_report"] or {}).get("verified") if info["grounding_report"] else None,
            "trace_steps": len(info["trace"]),
        })
    return {"runs": entries, "strategies": get_all_strategy_descriptions()}


@router.get("/runs/{run_id}")
def get_run_detail(run_id: str) -> dict[str, Any]:
    """Return full artifacts, curves, traces, and code for a specific run directory."""
    runs_dir = Path(_ws_override("RUNS_DIR", RUNS_DIR))
    safe_name = Path(run_id).name
    target = (runs_dir / safe_name).resolve()
    if not target.exists() or not target.is_dir() or target.parent != runs_dir.resolve():
        raise HTTPException(status_code=404, detail="Run not found")
    return inspect_run_dir(target)


@router.get("/swarm/presets-detail")
def swarm_presets_detail() -> dict[str, Any]:
    """Return full YAML preset definitions including role allowlists and iteration caps."""
    presets = _ws_override("PRESETS", PRESETS)
    out = {}
    for name, cfg in presets.items():
        out[name] = {
            "name": name,
            "description": cfg.get("description", ""),
            "max_iterations": cfg.get("max_iterations", 8),
            "inter_worker_cooldown": cfg.get("inter_worker_cooldown", 2),
            "roles": [
                {
                    "name": r.get("name"),
                    "tools": r.get("tools", []),
                    "readonly": r.get("readonly", True),
                    "max_iterations": r.get("max_iterations", cfg.get("max_iterations", 8)),
                }
                for r in cfg.get("roles", [])
            ],
        }
    return {"presets": out}


@router.get("/swarm/history")
def swarm_history(limit: int = Query(default=10, ge=1, le=30)) -> dict[str, Any]:
    """Return recent persisted swarm runs from runs/ with role checkpoints & grounding reports."""
    runs_dir = Path(_ws_override("RUNS_DIR", RUNS_DIR))
    if not runs_dir.exists():
        return {"swarms": []}
    dirs = [p for p in runs_dir.iterdir() if p.is_dir()]
    dirs.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    swarms: list[dict[str, Any]] = []
    for p in dirs:
        if len(swarms) >= limit:
            break
        if (p / "swarm_manifest.json").exists() or list(p.glob("*_checkpoint.json")):
            swarms.append(inspect_run_dir(p))
    return {"swarms": swarms}
