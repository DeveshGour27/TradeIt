"""Bash tool (restricted)."""
import json
import os
import subprocess
import sys
from pathlib import Path
from src.tools.base import BaseTool

class BashTool(BaseTool):
    name = "bash"
    description = "Run a shell command (timeout 30s)."
    parameters = {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]}
    readonly = False
    def execute(self, command="", **kw):
        try:
            env = os.environ.copy()
            venv_bin = str(Path(sys.executable).resolve().parent)
            env["PATH"] = venv_bin + os.pathsep + env.get("PATH", "")
            r = subprocess.run(command, shell=True, capture_output=True, text=True, timeout=30, env=env)
            return json.dumps({"stdout": r.stdout[:4000], "stderr": r.stderr[:2000], "rc": r.returncode})
        except subprocess.TimeoutExpired:
            return json.dumps({"error": "timeout"})
        except Exception as e:
            return json.dumps({"error": str(e)})
