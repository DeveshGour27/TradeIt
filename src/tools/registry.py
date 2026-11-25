"""Tool registry with canonical-key dedup helpers."""
from src.tools.base import ToolCatalog
from src.tools.paper_trade import PaperTradeTool, PaperAuditLogTool

__all__ = ["ToolCatalog", "PaperTradeTool", "PaperAuditLogTool"]
