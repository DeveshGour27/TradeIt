"""Safeguarded workstation reset endpoints."""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException

from src.trading.paper_engine import PaperEngine
from src.workstation.schemas import ResetWorkstationRequest
from src.workstation.utils import RUNS_DIR, _count_saved_runs, _ws_override

router = APIRouter()


@router.get("/reset/summary")
def reset_summary() -> dict[str, Any]:
    """Preview counts of persisted SQLite records and run directories prior to a full reset."""
    pe_cls = _ws_override("PaperEngine", PaperEngine)
    pe = pe_cls()
    try:
        positions = pe.get_positions()
        trade_count = int(pe.conn.execute("SELECT COUNT(*) FROM trades").fetchone()[0])
        audit_count = int(pe.conn.execute("SELECT COUNT(*) FROM audit").fetchone()[0])
        cash = round(float(pe.get_cash()), 2)
        halted = pe.is_halted()
    finally:
        pe.conn.close()
    return {
        "open_positions": len(positions),
        "trade_count": trade_count,
        "audit_count": audit_count,
        "saved_runs": _count_saved_runs(),
        "current_cash": cash,
        "halted": halted,
        "restored_capital": 1000000.0,
    }


@router.post("/reset")
def reset_workstation(req: ResetWorkstationRequest) -> dict[str, Any]:
    """Fully reset SQLite portfolio, ledger, controls, and persisted backtest/swarm runs."""
    from src import main as main_mod

    if req.confirm.strip() != "RESET_ALL_DATA":
        raise HTTPException(
            status_code=400,
            detail="Explicit confirmation token RESET_ALL_DATA is required.",
        )

    with main_mod._swarm_lock:
        if main_mod._swarm_running:
            raise HTTPException(
                status_code=409,
                detail="Swarm committee execution is currently active. Halt or wait before resetting.",
            )
        main_mod._halted = False
        main_mod._swarm_preset = None
        main_mod._swarm_target = None
        main_mod._swarm_events.clear()
        main_mod._swarm_current_role = None
        main_mod._swarm_completed_roles.clear()

    pe_cls = _ws_override("PaperEngine", PaperEngine)
    pe = pe_cls()
    try:
        pe_stats = pe.reset_all(initial_capital=1000000.0)
    finally:
        pe.conn.close()

    from src.workstation.evaluation import clear
    from src.workstation import replay
    replay.clear()
    clear()
    cleared_runs = 0
    runs_root = Path(_ws_override("RUNS_DIR", RUNS_DIR)).resolve()
    if runs_root.exists():
        for child in list(runs_root.iterdir()):
            resolved_child = child.resolve()
            if resolved_child.parent != runs_root:
                continue
            if resolved_child.is_dir():
                shutil.rmtree(resolved_child)
                cleared_runs += 1
            elif resolved_child.is_file():
                resolved_child.unlink()
                cleared_runs += 1

    return {
        "status": "reset_complete",
        **pe_stats,
        "cleared_runs": cleared_runs,
    }
