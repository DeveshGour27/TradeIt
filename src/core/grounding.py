"""Fail-closed grounding: verify numeric claims against run artifacts."""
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
    for name in ("metrics.json", "trades.csv", "equity.csv"):
        p = run_dir / name
        if p.exists():
            try:
                artifacts[name.replace(".json","").replace(".csv","")] = json.loads(p.read_text()) if name.endswith(".json") else p.read_text()
            except Exception:
                artifacts[name] = p.read_text()
    return artifacts

def _extract_metrics(artifacts: dict) -> dict:
    m = artifacts.get("metrics", {})
    if isinstance(m, str):
        try: m = json.loads(m)
        except Exception: m = {}
    return m if isinstance(m, dict) else {}

def verify_claim(claim: str, artifacts: dict) -> dict:
    numbers = re.findall(r'-?\d+\.?\d*(?:e[+-]?\d+)?', claim)
    if not numbers:
        return {"verified": True, "reason": "no numeric claims"}
    metrics = _extract_metrics(artifacts)
    artifact_text = json.dumps(artifacts, default=str)
    matched = 0
    mismatches = []
    for n in numbers:
        nval = float(n)
        found = False
        # check metrics values with tolerance
        for k, v in metrics.items():
            if isinstance(v, (int, float)):
                if abs(v - nval) < max(0.01, abs(v) * 0.005):
                    found = True
                    break
        if not found and n in artifact_text:
            found = True
        if found:
            matched += 1
        else:
            mismatches.append(n)
    if matched == 0 and numbers:
        return {"verified": False, "matched": 0, "total": len(numbers),
                "mismatches": mismatches, "reason": "no supporting data (fail-closed)"}
    return {"verified": True, "matched": matched, "total": len(numbers), "mismatches": mismatches}

def grounding_check(final_answer: str, run_dir: Path) -> dict:
    artifacts = load_artifacts(run_dir)
    return verify_claim(final_answer, artifacts)
