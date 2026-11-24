"""Base tool + readonly/mutating classification."""
import json
from abc import ABC, abstractmethod
from typing import Any

class BaseTool(ABC):
    name: str = ""
    description: str = ""
    parameters: dict = {}
    readonly: bool = True

    @abstractmethod
    def execute(self, **kwargs) -> str:
        ...

    def to_schema(self) -> dict:
        return {"type": "function", "function": {
            "name": self.name, "description": self.description,
            "parameters": self.parameters}}

    def canonical_key(self, args: dict) -> tuple:
        return (self.name, json.dumps(args, sort_keys=True, default=str))

class ToolCatalog:
    def __init__(self):
        self._tools: dict[str, BaseTool] = {}
        self._loaded: set[str] = set()

    def register(self, tool: BaseTool):
        self._tools[tool.name] = tool

    @property
    def tool_names(self) -> list[str]:
        return list(self._tools.keys())

    def get(self, name) -> BaseTool | None:
        return self._tools.get(name)

    def hint(self, name) -> str:
        t = self._tools[name]
        d = " ".join((t.description or "").split())
        return d[:80] + ("…" if len(d) > 80 else "")

    def catalog_text(self) -> str:
        return "\n".join(f"- {n}: {self.hint(n)}" for n in self._tools if n != "load_tools")

    def schemas(self, names=None) -> list[dict]:
        names = names or list(self._loaded)
        return [self._tools[n].to_schema() for n in names if n in self._tools]

    def load(self, names: list[str]) -> dict:
        unknown = [n for n in names if n not in self._tools]
        if unknown:
            return {"status": "error", "unknown": unknown}
        self._loaded.update(names)
        return {"status": "ok", "loaded": names}

    def reset_exposure(self):
        self._loaded = {"load_tools"}
