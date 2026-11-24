"""AST-scrubbed sandbox subprocess runner."""
import ast, subprocess, sys, resource, tempfile, os
from pathlib import Path

BLOCKED_IMPORTS = {"os", "sys", "subprocess", "shutil", "socket", "urllib", "requests", "httpx"}
BLOCKED_CALLS = {"eval", "exec", "compile", "open", "__import__", "getattr", "setattr"}

class ASTScrubber(ast.NodeVisitor):
    def __init__(self):
        self.violations = []
    def visit_Import(self, node):
        for a in node.names:
            if a.name.split(".")[0] in BLOCKED_IMPORTS:
                self.violations.append(f"blocked import: {a.name}")
        self.generic_visit(node)
    def visit_ImportFrom(self, node):
        if node.module and node.module.split(".")[0] in BLOCKED_IMPORTS:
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

def run_sandbox(code: str, timeout=120, rlimit_as_mb=2048, workdir=None) -> dict:
    violations = scrub(code)
    if violations:
        return {"status": "blocked", "violations": violations, "stdout": "", "stderr": ""}
    workdir = Path(workdir or tempfile.mkdtemp())
    code_file = workdir / "script.py"
    code_file.write_text(code)
    def _set_limits():
        try:
            resource.setrlimit(resource.RLIMIT_AS, (rlimit_as_mb * 1024 * 1024, rlimit_as_mb * 1024 * 1024))
        except Exception:
            pass
    try:
        proc = subprocess.run([sys.executable, str(code_file)], capture_output=True, text=True,
                              timeout=timeout, cwd=str(workdir), preexec_fn=_set_limits)
        return {"status": "ok" if proc.returncode == 0 else "error",
                "returncode": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr,
                "workdir": str(workdir)}
    except subprocess.TimeoutExpired:
        return {"status": "timeout", "stdout": "", "stderr": "execution timed out"}
