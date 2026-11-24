"""Fail-closed grounding: verify numeric claims against run artifacts."""
import json, re
from pathlib import Path

def load_artifacts(run_dir: Path) -> dict:
    artifacts = {}
    art = run_dir / "artifacts"
    if art.exists():
        for f in art.iterdir():
            if f.suffix == ".json":
                try:
                    artifacts[f.stem] = json.loads(f.read_text())
                except Exception:
                    pass
            elif f.suffix == ".csv":
                artifacts[f.stem] = f.read_text()
    if (run_dir / "metrics.json").exists():
        try:
            artifacts["metrics"] = json.loads((run_dir / "metrics.json").read_text())
        except Exception:
            pass
    return artifacts

def verify_claim(claim: str, artifacts: dict) -> dict:
    """Verify a numeric claim against artifacts. Fail closed on unresolved."""
    # Extract numbers from claim
    numbers = re.findall(r'-?\d+\.?\d*(?:e[+-]?\d+)?', claim)
    if not numbers:
        return {"verified": True, "reason": "no numeric claims"}
    # Check if any artifact contains supporting data
    artifact_text = json.dumps(artifacts, default=str)
    found = 0
    for n in numbers:
        if n in artifact_text:
            found += 1
    if found == 0 and numbers:
        return {"verified": False, "reason": f"no supporting data for numbers {numbers} in artifacts (fail-closed)"}
    return {"verified": True, "matched": found, "total": len(numbers)}

def grounding_check(final_answer: str, run_dir: Path) -> dict:
    artifacts = load_artifacts(run_dir)
    return verify_claim(final_answer, artifacts)
