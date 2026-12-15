"""Deferred tool schema exposure — 5-7 core schemas always loaded + load_tools."""
import json
from src.tools.base import ToolCatalog, BaseTool

# Core trading tools always loaded (fit inside Groq's 8k TPM budget)
ALWAYS_LOADED = [
    "market_data", "backtest", "paper_trade", "paper_audit_log", "stock_fundamentals"
]

# Secondary tools loaded on demand via load_tools
DEFERRED = ["fred_macro", "web_search", "web_reader", "read_file", "write_file", "edit_file", "bash", "load_skill", "swarm"]

CORE_TOOLS = ["load_tools", "market_data", "backtest", "paper_trade", "paper_audit_log", "stock_fundamentals"]


class LoadToolsTool(BaseTool):
    name = "load_tools"
    description = "Load full argument schemas for tools named in the catalog."
    parameters = {"type": "object", "properties": {"names": {"type": "array", "items": {"type": "string"}}}, "required": ["names"]}
    readonly = True
    parallel_safe = False
    def __init__(self, catalog):
        self.catalog = catalog
    def execute(self, names=None, **kw):
        return json.dumps(self.catalog.load(names or []))


def prepare_catalog(catalog: ToolCatalog) -> ToolCatalog:
    # register load_tools if not present
    if "load_tools" not in catalog.tool_names:
        catalog.register(LoadToolsTool(catalog))
    catalog.reset_exposure()
    real_tools = [n for n in catalog.tool_names if n != "load_tools"]
    has_cli_core = any(n in catalog.tool_names for n in ALWAYS_LOADED)
    if len(real_tools) <= 7 or (not has_cli_core and len(real_tools) <= 10):
        # Targeted agent/role catalogs fit in token budget directly; preload all to avoid load_tools hops
        for n in real_tools:
            catalog._loaded.add(n)
        catalog._loaded.discard("load_tools")
        return catalog
    # ALWAYS load these core tools first (they fit in free-tier token budget)
    for n in ALWAYS_LOADED:
        if n in catalog.tool_names:
            catalog._loaded.add(n)
    # Secondary tools remain deferred (loaded only when load_tools is called)
    return catalog
