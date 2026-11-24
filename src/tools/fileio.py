"""File I/O tools with path safety."""
import json
from pathlib import Path
from src.tools.base import BaseTool

ALLOWED_ROOTS = [Path(".").resolve(), Path("runs").resolve(), Path("data").resolve(), Path("skills").resolve()]

def _safe(path):
    p = Path(path).resolve()
    if not any(str(p).startswith(str(r)) for r in ALLOWED_ROOTS):
        return None
    return p

class ReadFileTool(BaseTool):
    name = "read_file"
    description = "Read a file's contents (path-safe)."
    parameters = {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}
    readonly = True
    def execute(self, path="", **kw):
        p = _safe(path)
        if not p or not p.exists():
            return json.dumps({"error": "file not found or path not allowed"})
        return p.read_text()[:8000]

class WriteFileTool(BaseTool):
    name = "write_file"
    description = "Write content to a file (path-safe)."
    parameters = {"type": "object", "properties": {"path": {"type": "string"}, "content": {"type": "string"}}, "required": ["path", "content"]}
    readonly = False
    def execute(self, path="", content="", **kw):
        p = _safe(path)
        if not p:
            return json.dumps({"error": "path not allowed"})
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
        return json.dumps({"status": "ok", "path": str(p)})

class EditFileTool(BaseTool):
    name = "edit_file"
    description = "Replace exact text in a file."
    parameters = {"type": "object", "properties": {"path": {"type": "string"}, "old": {"type": "string"}, "new": {"type": "string"}}, "required": ["path", "old", "new"]}
    readonly = False
    def execute(self, path="", old="", new="", **kw):
        p = _safe(path)
        if not p or not p.exists():
            return json.dumps({"error": "file not found"})
        txt = p.read_text()
        if old not in txt:
            return json.dumps({"error": "old text not found"})
        p.write_text(txt.replace(old, new, 1))
        return json.dumps({"status": "ok"})
