"""Server-owned research capabilities. Presets can only narrow these grants."""

import json
import re
from pathlib import Path

from src.tools.base import BaseTool
from src.tools.market import MarketDataTool
from src.tools.stock_fundamentals import StockFundamentalsTool
from src.tools.paper_trade import PaperAuditLogTool
from src.tools.load_skill import LoadSkillTool
from src.tools.fred_macro import FredMacroTool
from src.tools.web_search import WebSearchTool

PUBLIC = {"market_data", "stock_fundamentals", "load_skill", "fred_macro", "web_search"}
ANALYST = PUBLIC | {"read_file", "backtest"}
ROLE_GRANTS = {
    "data_scout": {"market_data", "stock_fundamentals"},
    "quant_dev": {"market_data", "stock_fundamentals", "backtest", "read_file"},
    "risk_reviewer": {"market_data", "stock_fundamentals", "fred_macro", "read_file", "load_skill"},
    "portfolio_auditor": {"market_data", "stock_fundamentals", "read_file", "load_skill"},
    "risk_officer": {"read_file", "load_skill"},
    "bull": {"market_data", "stock_fundamentals", "backtest", "read_file", "load_skill"},
    "bear": {"market_data", "stock_fundamentals", "backtest", "read_file", "load_skill"},
}
BUILTIN_PRESETS = ("bull_bear_committee", "quant_research", "risk_audit")


def route_research(preset: str, target: str) -> tuple[str, str]:
    if preset != "auto":
        return preset, "Explicit committee selection"
    if re.search(r"\b(backtest|strategy|strategies|quant|momentum|breakout|sharpe)\b", target, re.I):
        return "quant_research", "Strategy or historical performance question"
    if re.search(r"\b(risk|exposure|audit|drawdown|portfolio)\b", target, re.I):
        return "risk_audit", "Risk assessment using public evidence only"
    return "bull_bear_committee", "Compare upside and downside evidence"


def allowed_tools(preset: str, role: str, requested: list[str], private: bool = False) -> list[str]:
    allowed = ROLE_GRANTS.get(role, set()) if preset in BUILTIN_PRESETS else ANALYST
    if private and preset == "risk_audit" and role == "portfolio_auditor":
        allowed = allowed | {"paper_audit_log"}
    return sorted(allowed.intersection(requested))


class EvidenceReader(BaseTool):
    name = "read_file"
    description = "Read shared metrics or audit evidence supplied by the research runtime."
    parameters = {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}

    def __init__(self, root: Path | None):
        self.root = root

    def execute(self, path="", **kwargs):
        if self.root and Path(path).name in ("metrics.json", "audit_log.json"):
            file = self.root / Path(path).name
            if file.is_file() and not file.is_symlink():
                return file.read_text()[:8000]
        return json.dumps({"error": "No such shared evidence"})


class ResearchBacktest(BaseTool):
    name = "backtest"
    description = "Simulate a registered strategy on daily bars. Accepts structured parameters only."
    parameters = {
        "type": "object",
        "properties": {
            "strategy": {"type": "string"},
            "symbol": {"type": "string"},
            "period": {"type": "string"},
            "capital": {"type": "number"},
        },
        "required": ["strategy", "symbol"],
        "additionalProperties": False,
    }
    readonly = False

    def execute(self, strategy, symbol, period="1y", capital=100000):
        from src.workstation.routers.backtest import run_backtest_endpoint
        from src.workstation.schemas import BacktestRunRequest

        req = BacktestRunRequest(strategy=strategy, symbol=symbol, period=period, capital=capital, auto_size=True)
        result = run_backtest_endpoint(req)
        return json.dumps(
            {"status": result["status"], "run_id": result["run_id"], "metrics": result["run"].get("metrics", {})}
        )


class ResearchTool(BaseTool):
    """Validate file-backed lookup parameters and share successful results within a run."""

    def __init__(self, tool: BaseTool, cache: dict | None):
        self.tool = tool
        self.name = tool.name
        self.parameters = tool.parameters
        self.description = tool.description
        self.readonly = tool.readonly
        self.cache = cache

    def execute(self, **kwargs):
        missing = set(self.parameters.get("required", [])) - kwargs.keys()
        if missing or set(kwargs) - self.parameters["properties"].keys():
            return json.dumps({"error": "Unexpected tool arguments"})
        for key in ("symbol", "section", "series_id", "name", "interval", "period", "strategy"):
            if key in kwargs and not re.fullmatch(r"[a-zA-Z0-9_&.^= -]{1,80}", str(kwargs[key])):
                return json.dumps({"error": "Invalid lookup parameter"})
        for name in ("max_results", "limit"):
            if name in kwargs and (type(kwargs[name]) is not int or not 1 <= kwargs[name] <= 50):
                return json.dumps({"error": "Result limit must be between 1 and 50"})
        if self.name == "read_file" or self.cache is None:
            return self.tool.execute(**kwargs)
        key = self.canonical_key(kwargs)
        if key not in self.cache:
            output = self.tool.execute(**kwargs)
            if '"error"' in output or '"status": "blocked"' in output:
                return output
            self.cache[key] = output
        return self.cache[key]


def research_tools(root=None, cache=None):
    tools = [
        MarketDataTool(),
        StockFundamentalsTool(),
        ResearchBacktest(),
        LoadSkillTool(),
        FredMacroTool(),
        WebSearchTool(),
        EvidenceReader(root),
        PaperAuditLogTool(),
    ]
    return {tool.name: ResearchTool(tool, cache) for tool in tools}
