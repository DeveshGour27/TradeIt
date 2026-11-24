"""SKILL.md loader."""
import json
from pathlib import Path
from src.tools.base import BaseTool

SKILLS_DIR = Path("skills")

class LoadSkillTool(BaseTool):
    name = "load_skill"
    description = "Load a skill's SKILL.md content by name."
    parameters = {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}
    readonly = True
    def execute(self, name="", **kw):
        p = SKILLS_DIR / f"{name}.md"
        if not p.exists():
            # try subdirectory
            matches = list(SKILLS_DIR.rglob(f"{name}.md"))
            if matches:
                p = matches[0]
            else:
                return json.dumps({"error": f"skill '{name}' not found"})
        return p.read_text()[:6000]
