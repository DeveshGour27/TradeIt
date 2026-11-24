"""AST-scrubbed sandbox subprocess runner with safe artifact helper."""
import ast, subprocess, sys, resource, tempfile, os, json
from pathlib import Path

SAFE_IMPORTS = {"yfinance", "pandas", "numpy", "json", "csv", "math", "datetime", "statistics", "typing"}
BLOCKED_CALLS = {"eval", "exec", "compile", "open", "__import__", "getattr", "setattr", "input"}

class ASTScrubber(ast.NodeVisitor):
    def __init__(self):
        self.violations = []
    def visit_Import(self, node):
        for a in node.names:
            if a.name.split(".")[0] not in SAFE_IMPORTS:
                self.violations.append(f"blocked import: {a.name}")
        self.generic_visit(node)
    def visit_ImportFrom(self, node):
        if node.module and node.module.split(".")[0] not in SAFE_IMPORTS:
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
import json, os
def save_artifacts(trades_df=None, equity_df=None, metrics_dict=None):
    run_dir = os.environ.get("RUN_DIR", ".")
    import pandas as pd
    if trades_df is not None:
        (pd.DataFrame(trades_df) if not isinstance(trades_df, pd.DataFrame) else trades_df).to_csv(os.path.join(run_dir, "trades.csv"), index=False)
    if equity_df is not None:
        (pd.DataFrame(equity_df) if not isinstance(equity_df, pd.DataFrame) else equity_df).to_csv(os.path.join(run_dir, "equity.csv"), index=False)
    if metrics_dict is not None:
        with open(os.path.join(run_dir, "metrics.json"), "w") as f:
            json.dump(metrics_dict, f, indent=2, default=str)
'''

def run_sandbox(code: str, timeout=120, rlimit_as_mb=2048, workdir=None) -> dict:
    violations = scrub(code)
    if violations:
        return {"status": "blocked", "violations": violations, "stdout": "", "stderr": ""}
    workdir = Path(workdir or tempfile.mkdtemp())
    code_file = workdir / "script.py"
    full_code = HELPER_CODE + "\n" + code
    code_file.write_text(full_code)
    env = os.environ.copy()
    env["RUN_DIR"] = str(workdir)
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
