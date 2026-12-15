"""AST-scrubbed sandbox subprocess runner with safe artifact helper."""
import ast
import os
import resource
import subprocess
import sys
import tempfile
from pathlib import Path

SAFE_IMPORTS = {
    "yfinance", "pandas", "numpy", "json", "csv", "math",
    "datetime", "statistics", "typing", "strategies", "indian_fees",
}
SAFE_MODULE_PATHS = {"src.trading.simulation", "src.trading.indian_fees", "src.trading.ticker"}
BLOCKED_CALLS = {"eval", "exec", "compile", "open", "__import__", "getattr", "setattr", "input"}

class ASTScrubber(ast.NodeVisitor):
    def __init__(self):
        self.violations = []
    def _is_safe_module(self, mod: str) -> bool:
        return mod in SAFE_MODULE_PATHS or mod.split(".")[0] in SAFE_IMPORTS
    def visit_Import(self, node):
        for a in node.names:
            if not self._is_safe_module(a.name):
                self.violations.append(f"blocked import: {a.name}")
        self.generic_visit(node)
    def visit_ImportFrom(self, node):
        if node.module and not self._is_safe_module(node.module):
            self.violations.append(f"blocked import: {node.module}")
        self.generic_visit(node)
    def visit_Call(self, node):
        if isinstance(node.func, ast.Name) and node.func.id in BLOCKED_CALLS:
            self.violations.append(f"blocked call: {node.func.id}")
        self.generic_visit(node)

def scrub(code: str) -> list[str]:
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return [f"syntax error: {e}"]
    s = ASTScrubber()
    s.visit(tree)
    return s.violations

HELPER_CODE = '''
import json, math, os
try:
    import numpy as _np
except Exception:
    _np = None

def _sanitize_json(obj):
    if obj is None or isinstance(obj, (str, int)):
        return obj
    if isinstance(obj, bool):
        return obj
    if isinstance(obj, float):
        return None if (math.isnan(obj) or math.isinf(obj)) else obj
    if _np is not None:
        if isinstance(obj, _np.bool_):
            return bool(obj)
        if isinstance(obj, _np.integer):
            return int(obj)
        if isinstance(obj, _np.floating):
            v = float(obj)
            return None if (math.isnan(v) or math.isinf(v)) else v
        if isinstance(obj, _np.ndarray):
            return [_sanitize_json(x) for x in obj.tolist()]
    if isinstance(obj, dict):
        return {str(k): _sanitize_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [_sanitize_json(x) for x in obj]
    if hasattr(obj, "tolist"):
        return _sanitize_json(obj.tolist())
    if hasattr(obj, "item"):
        return _sanitize_json(obj.item())
    return str(obj)

_orig_json_dumps = json.dumps
_orig_json_dump = json.dump

def _safe_json_dumps(obj, *args, **kwargs):
    kwargs.setdefault("default", str)
    return _orig_json_dumps(_sanitize_json(obj), *args, **kwargs)

def _safe_json_dump(obj, fp, *args, **kwargs):
    kwargs.setdefault("default", str)
    return _orig_json_dump(_sanitize_json(obj), fp, *args, **kwargs)

json.dumps = _safe_json_dumps
json.dump = _safe_json_dump

def save_artifacts(trades_df=None, equity_df=None, metrics_dict=None):
    run_dir = os.environ.get("RUN_DIR", ".")
    import pandas as pd
    if trades_df is not None:
        (pd.DataFrame(trades_df) if not isinstance(trades_df, pd.DataFrame) else trades_df).to_csv(os.path.join(run_dir, "trades.csv"), index=False)
    if equity_df is not None:
        (pd.DataFrame(equity_df) if not isinstance(equity_df, pd.DataFrame) else equity_df).to_csv(os.path.join(run_dir, "equity.csv"), index=False)
    if metrics_dict is not None:
        with open(os.path.join(run_dir, "metrics.json"), "w") as f:
            _orig_json_dump(_sanitize_json(metrics_dict), f, indent=2, default=str)
'''

def run_sandbox(code: str, timeout=120, rlimit_as_mb=2048, workdir=None) -> dict:
    violations = scrub(code)
    if violations:
        return {"status": "blocked", "violations": violations, "stdout": "", "stderr": ""}
    workdir = Path(workdir or tempfile.mkdtemp()).resolve()
    workdir.mkdir(parents=True, exist_ok=True)
    code_file = (workdir / "script.py").resolve()
    full_code = HELPER_CODE + "\n" + code
    code_file.write_text(full_code)
    env = {key: os.environ[key] for key in ("PATH", "LANG", "TZ") if key in os.environ}
    env.update(OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", PYTHONDONTWRITEBYTECODE="1")
    env["RUN_DIR"] = str(workdir)
    project_root = Path(__file__).resolve().parent.parent.parent
    trading_dir = project_root / "src" / "trading"
    env["PYTHONPATH"] = os.pathsep.join([str(project_root), str(trading_dir), env.get("PYTHONPATH", "")]).rstrip(os.pathsep)
    def _set_limits():
        try:
            resource.setrlimit(resource.RLIMIT_AS, (rlimit_as_mb * 1024 * 1024, rlimit_as_mb * 1024 * 1024))
        except Exception:
            pass
    try:
        proc = subprocess.run([sys.executable, str(code_file)], capture_output=True, text=True,
                              timeout=timeout, cwd=str(workdir), preexec_fn=_set_limits, env=env)
        # check for artifacts
        artifacts = {}
        for name in ("trades.csv", "equity.csv", "metrics.json"):
            p = workdir / name
            if p.exists():
                artifacts[name] = p.read_text()[:2000]
        return {"status": "ok" if proc.returncode == 0 else "error",
                "returncode": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr,
                "workdir": str(workdir), "artifacts": artifacts}
    except subprocess.TimeoutExpired:
        return {"status": "timeout", "stdout": "", "stderr": "execution timed out"}
