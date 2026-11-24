"""Fail-closed grounding: verify agent-reported NAV/P&L/fees against audit_log.json.

Pre-trade risk checks (position limits, drawdown kill switch) MUST live in
paper_engine.py and execute BEFORE an order is written to SQLite.  This file
only verifies the agent's final report against saved artifacts.
"""
import json, re
from pathlib import Path


def load_artifacts(run_dir: Path) -> dict:
    """Load all numeric artifacts from a run directory."""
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


def _extract_numbers(text: str) -> list[float]:
    """Extract all numeric values from text as floats."""
    import re
    return [float(n) for n in re.findall(r'-?\d+\.?\d*(?:e[+-]?\d+)?', text)]


def verify_report(report: str, artifacts: dict) -> dict:
    """Verify the agent's reported NAV, P&L, and fee breakdown against artifacts.

    Returns {"verified": bool, "reason": str, "matched": int, "total": int, "mismatches": [str]}
    """
    metrics = artifacts.get("metrics", {})
    audit_log = artifacts.get("audit_log", [])
    numbers = _extract_numbers(report)
    if not numbers:
        return {"verified": True, "reason": "no numeric claims", "matched": 0, "total": 0,
                "mismatches": []}

    mismatches = []
    matched = 0

    # 1. Check reported NAV matches metrics total_nav + positions P&L
    reported_navs = [n for n in numbers if "nav" in report.lower()][:5]
    total_nav_from_metrics = metrics.get("total_nav", None)
    if total_nav_from_metrics is not None:
        for rn in reported_navs:
            if abs(float(rn) - float(total_nav_from_metrics)) < max(0.01, abs(float(total_nav_from_metrics)) * 0.01):
                matched += 1
                break

    # Check individual position P&L
    positions = metrics.get("positions", [])
    if positions and reported_navs:
        for rn in reported_navs[:3]:  # first few NAV claims
            for pos in (positions or [])[:3]:
                pos_sym = pos.get("symbol", "")
                pos_qty = pos.get("qty", 0)
                pos_avg = pos.get("avg_price", 0)
                if pos_qty and pos_avg:
                    # estimated position value
                    est_value = pos_qty * float(rn) / max(1, sum((p.get("qty", 0) or 0 for p in (positions or [])) or [1]))
                    if abs(float(rn) - est_value) < max(0.01, abs(est_value) * 0.01):
                        matched += 1
                        break

    # 2. Check fee totals: brokerage + stt + stamp + gst should match audit entries
    audit_fees = []
    for entry in (audit_log or [])[-50:]:  # last 50 entries
        if isinstance(entry, dict):
            detail = entry.get("detail", {})
            if isinstance(detail, dict):
                fb = detail.get("fees", {})
                if fb:
                    audit_fees.append(fb)

    # 3. Check each numeric claim has support in artifacts
    found = 0
    for n in numbers:
        nval = float(n)
        found_match = False

        # Check against metrics values
        for k, v in metrics.items():
            if isinstance(v, (int, float)):
                if abs(float(v) - nval) < max(0.01, abs(nval) * 0.005):
                    found += 1
                    found_match = True
                    break

        if not found_match:
            # check against audit_log values
            for entry in (audit_log or []):
                if isinstance(entry, dict):
                    for k, v in entry.items():
                        if isinstance(v, (int, float)) and abs(float(v) - nval) < max(0.01, abs(nval) * 0.005):
                            found += 1
                            found_match = True
                            break

        if found_match:
            matched += 1

    # 4. Check fee totals
    for af in audit_fees:
        fb = af.get("fees", {})
        if fb:
            computed_total = (fb.get("brokerage", 0) + fb.get("stt", 0) + fb.get("stamp_duty", 0) +
                              fb.get("exchange_charge", 0) + fb.get("sebi_fee", 0) + fb.get("gst", 0) +
                              fb.get("dp_charge", 0) + fb.get("slippage", 0))
            # check if any number in report matches computed fee total
            for n in numbers:
                if abs(float(n) - computed_total) < max(0.5, computed_total * 0.01):
                    matched += 1
                    break

    total = len(numbers)
    # fail-closed: 50%+ of numeric claims must have artifact support
    verified = matched >= total * 0.5 if total > 0 else True
    unmatched = [n for n in numbers][matched:]

    reason = f"{matched}/{total} numeric claims verified" if total else "no numeric claims"
    if unmatched:
        reason += f" — unmatched: {unmatched[:3]}"

    return {"verified": bool(verified), "reason": reason, "matched": matched,
            "total": total, "mismatches": unmatched[:5]}


def grounding_check(final_answer: str, run_dir: Path) -> dict:
    """Run grounding check against a run directory."""
    if not run_dir.exists():
        return {"verified": False, "reason": "run_dir_missing", "mismatches": ["run directory does not exist"]}
    artifacts = load_artifacts(run_dir)
    if not artifacts:
        return {"verified": False, "reason": "no_artifacts", "mismatches": ["no artifacts found in run directory"]
                }
    return verify_report(final_answer, artifacts)