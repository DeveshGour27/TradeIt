"""Deferred tool schema exposure — 5-7 core schemas + load_tools."""
import json
from src.tools.base import ToolCatalog, BaseTool

CORE_TOOLS = ["load_tools", "read_file", "write_file", "bash", "market_data", "backtest"]

class LoadToolsTool(BaseTool):
    name = "load_tools"
    description = "Load full argument schemas for tools named in the catalog."
    parameters = {"type": "object", "properties": {"names": {"type": "array", "items": {"type": "string"}}}, "required": ["names"]}
    readonly = True
    def __init__(self, catalog):
        self.catalog = catalog
    def execute(self, names=None, **kw):
        return json.dumps(self.catalog.load(names or []))

def prepare_catalog(catalog: ToolCatalog) -> ToolCatalog:
    # register load_tools if not present
    if "load_tools" not in catalog.tool_names:
        catalog.register(LoadToolsTool(catalog))
    catalog.reset_exposure()
    for n in CORE_TOOLS:
        if n in catalog.tool_names:
            catalog._loaded.add(n)
    return catalog
