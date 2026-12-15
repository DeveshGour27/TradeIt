"""Checkpoint persistence for swarm worker resume.

Allows a swarm to resume from the last completed checkpoint instead
of re-running finished workers. Critical for free-tier quota protection
and fault tolerance.
"""
import json
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple

from src.swarm.worker import save_checkpoint, load_checkpoint


def clear_stale_artifacts(run_dir: Path) -> None:
    """Remove any leftover swartch scratch artifacts before a fresh run.

    Ensures no stale data from a previous swarm execution interferes
    with a new run.
    """
    # Remove old worker checkpoints
    for p in run_dir.glob("*_checkpoint.json"):
        p.unlink()
    # Remove old swarm manifest/result
    (run_dir / "swarm_manifest.json").unlink(missing_ok=True)
    (run_dir / "final_report.md").unlink(missing_ok=True)
    # Remove old role answer files (keep dir structure)
    for role_dir in run_dir.iterdir():
        if role_dir.is_dir() and role_dir.name not in ("code", "logs", "artifacts"):
            # Keep the dir but clear contents
            for f in role_dir.glob("*.json"):
                f.unlink(missing_ok=True)
            for f in role_dir.glob("*.md"):
                f.unlink(missing_ok=True)
            for f in role_dir.glob("*.jsonl"):
                f.unlink(missing_ok=True)


def persist_role_report(run_dir: Path, worker_name: str,
                        content: str, iterations: int,
                        llm_usage: Dict[str, int],
                        trace: List[Dict[str, Any]]) -> None:
    """Persist a single worker's output as a checkpoint.

    This is the primary mechanism for resume capability.
    """
    save_checkpoint(run_dir, worker_name, content, iterations, llm_usage, trace)


def resume_from_checkpoint(run_dir: Path, worker_names: List[str]) -> Tuple[bool, Dict[str, Any]]:
    """Check which workers have completed checkpoints and can be resumed.

    Returns:
        (can_resume, completed_states) where can_resume is True if ALL
        workers have checkpoints, and completed_states maps worker_name
        to its checkpoint data.
    """
    completed: Dict[str, Any] = {}
    all_done = True

    for wn in worker_names:
        cp = load_checkpoint(run_dir, wn)
        if cp is not None:
            completed[wn] = cp
        else:
            all_done = False
            break

    return all_done, completed


def _extract_manifest_verdict(text: str) -> str:
    import re
    m = re.search(
        r'(?:["\']?(?:recommendation|verdict)["\']?\*{0,2}\s*[:=-]\s*\*{0,2}["\']?)(buy|sell|hold)\b',
        text or "",
        re.IGNORECASE,
    )
    if m:
        return m.group(1).lower()
    vr_lower = (text or "").lower()
    if "buy" in vr_lower and "sell" not in vr_lower:
        return "buy"
    if "sell" in vr_lower and "buy" not in vr_lower:
        return "sell"
    return "hold"


def build_swarm_manifest(run_dir: Path, preset: str, target: str,
                         market: str, roles: List[str], status: str = "completed",
                         verdict: str | None = None, plan: dict | None = None) -> None:
    """Write a unified swarm_manifest.json after the swarm completes.

    Contains: preset, target, market, role list, verdict, pm_report,
    and timestamps for audit/reproducibility.
    """

    # Try to get PM report and verdict from base answer.md first
    pm_report = ""
    resolved_verdict = verdict or "hold"
    # Check base answer.md (written by _synthesize_pm)
    base_am = run_dir / "answer.md"
    if base_am.exists():
        pm_report = base_am.read_text()
        if verdict is None:
            resolved_verdict = _extract_manifest_verdict(pm_report)
    else:
        # Fallback: check last role's directory
        for role in roles:
            role_dir = run_dir / role
            if role == roles[-1] and role_dir.exists():
                am_path = role_dir / "answer.md"
                if am_path.exists():
                    pm_report = am_path.read_text()
                    if verdict is None:
                        resolved_verdict = _extract_manifest_verdict(pm_report)

    manifest = {
        "plan": plan or {},
        "preset": preset,
        "target": target,
        "market": market,
        "roles": roles,
        "status": status,
        "verdict": resolved_verdict,
        "pm_report": pm_report,
        "completed": time.time(),
    }
    (run_dir / "swarm_manifest.json").write_text(json.dumps(manifest, indent=2))
    # Also write final_report.md
    (run_dir / "final_report.md").write_text(f"# Swarm Report: {preset}\n\nTarget: {target}\n\n{pm_report or 'No PM report generated.'}")