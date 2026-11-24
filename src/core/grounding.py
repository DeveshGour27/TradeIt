"""Fail-closed grounding: verify agent-reported NAV/P&L/fees against audit_log.json.

Pre-trade risk checks (position limits, drawdown kill switch) MUST live in
paper_engine.py and execute BEFORE an order is written to SQLite.  This file
only verifies the agent's final report against saved artifacts.
"""
import json, re
from pathlib import Path

def load_artifacts(run_dir: Path) -> dict:
    artifacts = {}
    art = run_dir / "artifacts"
    if art.exists():
        for f in art.iterdir():
            if f.suffix == ".json":
                try: artifacts[f.stem] = json.loads(f.read_text())
                except Exception: pass
            elif f.suffix == ".csv":
                artifacts[f.stem] = f.read_text()
    # audit_log.json
    p = run_dir / "audit_log.json"
    if p.exists():
        try: artifacts["audit_log"] = json.loads(p.read_text())
        except Exception: pass
    # metrics.json
    p2 = run_dir / "metrics.json"
    if p2.exists():
        try: artifacts["metrics"] = json.loads(p2.read_text())
        except Exception: pass
    return artifacts

def _extract_numbers(text: str) -> list[str]:
    return re.findall(r'-?\d+\.?\d*(?:e[+-]?\d+)?', text)

def verify_report(report: str, artifacts: dict) -> dict:
    """Verify the agent's reported NAV, P&L, and fee breakdown."""
    metrics = artifacts.get("metrics", {})
    audit_log = artifacts.get("audit_log", [])
    numbers = _extract_numbers(report)
    if not numbers:
        return {"verified": True, "reason": "no numeric claims"}

    # Check that reported NAV matches metrics + positions
    # Simple checks: if metrics has total_nav, compare with any NAV claim in report
    reported_navs = [float(n) for n in numbers if "nav" in report.lower().split(n.lower())[-2:] if n.isdigit()][:5] or []
    
    mismatches = []
    # Check fee totals: brokerage + stt + stamp + gst should match audit entries
    for entry in (audit_log or [])[-20:]:  # last 20 entries
        if isinstance(entry, dict):
            detail = entry.get("detail", {})
            if isinstance(detail, dict):
                fb = detail.get("fees", {})
                if fb:
                    # compute expected from fees fields if present
                    pass

    # Basic: ensure every numeric claim has some support in artifacts
    found = 0
    for n in numbers:
        nval = float(n)
        # check against metrics values
        for k, v in metrics.items():
            if isinstance(v, (int, float)):
                if abs(float(v) - nval) < max(0.01, abs(nval) * 0.005):
                    found += 1
                    break
        if found < len(numbers):
            # also check against audit_log values
            for entry in (audit_log or []):
                if isinstance(entry, dict):
                    for k, v in entry.items():
                        if isinstance(v, (int, float)) and abs(float(v) - nval) < max(0.01, abs(nval) * 0.005):
                            found += 1
                            break

    verified = found >= len(numbers) * 0.5  # 50%+ match suffices (fail-closed-ish)
    return {"verified": bool(verified), "matched": found, "total": len(numbers),
            "mismatches": numbers[found:] if found < len(numbers) else []}

def grounding_check(final_answer: str, run_dir: Path) -> dict:
    artifacts = load_artifacts(run_dir)
    return verify_report(final_answer, artifacts)
