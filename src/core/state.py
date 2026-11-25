"""Run state persistence: run dirs, req.json, state.json, trace.jsonl, manifest."""
import hashlib
import json
import uuid
from pathlib import Path
from datetime import datetime

class RunStateStore:
    def __init__(self, runs_dir="runs"):
        self.runs_dir = Path(runs_dir)
        self.runs_dir.mkdir(parents=True, exist_ok=True)

    def create_run_dir(self) -> Path:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:18]
        suffix = uuid.uuid4().hex[:6]
        run_dir = self.runs_dir / f"{ts}_{suffix}"
        for sub in ("code", "logs", "artifacts"):
            (run_dir / sub).mkdir(parents=True, exist_ok=True)
        return run_dir

    def save_request(self, run_dir: Path, prompt: str, context: dict):
        (run_dir / "req.json").write_text(json.dumps({"prompt": prompt, "context": context}, indent=2))

    def mark_success(self, run_dir: Path):
        (run_dir / "state.json").write_text(json.dumps({"status": "success"}))

    def mark_failure(self, run_dir: Path, reason: str):
        (run_dir / "state.json").write_text(json.dumps({"status": "failed", "reason": reason}))

    def write_manifest(self, run_dir: Path, system_prompt: str, tool_names: list):
        manifest = {
            "system_prompt_hash": hashlib.sha256(system_prompt.encode()).hexdigest(),
            "tool_names": tool_names,
            "timestamp": datetime.now().isoformat(),
        }
        (run_dir / "run_manifest.json").write_text(json.dumps(manifest, indent=2))

    def append_trace(self, run_dir: Path, entry: dict):
        with open(run_dir / "trace.jsonl", "a") as f:
            f.write(json.dumps(entry, default=str) + "\n")
