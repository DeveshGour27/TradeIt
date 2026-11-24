"""Swarm runtime: orchestrates role-scoped AgentLoop instances."""
import json, threading, time, os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.agent.loop import AgentLoop
from src.agent.tool_loading import prepare_catalog
from src.core.state import RunStateStore
from src.swarm.handoff import build_handoff, pm_prompt
from src.tools.base import ToolCatalog, BaseTool


class RoleDef:
    """Definition of a single swarm role."""
    def __init__(self, name: str, system_prompt: str, tools: List[str], readonly: bool = True):
        self.name = name
        self.system_prompt = system_prompt
        self.tools = tools
        self.readonly = readonly


PRESETS: Dict[str, List[RoleDef]] = {
    "bull_bear_committee": [
        RoleDef(name="bull", system_prompt="You are a bullish analyst for Indian markets (NSE/BSE). "
              "Find reasons to buy. Use market_data, stock_fundamentals, backtest. All prices in INR.",
              tools=["market_data", "stock_fundamentals", "backtest", "read_file", "load_skill"], readonly=True),
        RoleDef(name="bear", system_prompt="You are a bearish analyst for Indian markets (NSE/BSE). "
              "Find reasons to sell/avoid. Focus on valuation, debt, regulatory risks, drawdowns. All prices in INR.",
              tools=["market_data", "stock_fundamentals", "backtest", "read_file", "load_skill"], readonly=True),
        RoleDef(name="pm", system_prompt="You are the Portfolio Manager. Synthesize the bull and bear reports "
              "into a final verdict with position sizing, risk assessment, and a clear buy/hold/sell recommendation. "
              "Do NOT re-fetch data; use only the evidence handed to you. All prices in INR.",
              tools=["read_file", "load_skill", "paper_trade"], readonly=False),
    ],
    "quant_research": [
        RoleDef(name="quant", system_prompt="You are a quant researcher. Design and backtest strategies for Indian markets (NSE/BSE). "
              "Use market_data, backtest, stock_fundamentals. Output metrics: total_return, sharpe_ratio, max_drawdown, num_trades, cagr. "
              "All prices in INR.",
              tools=["market_data", "backtest", "stock_fundamentals", "bash", "read_file", "write_file"], readonly=False),
        RoleDef(name="risk", system_prompt="You are a risk analyst. Evaluate the quant strategy's drawdown, VaR, position limits, fee impact (STT, stamp, GST, DP, slippage), "
              "and max drawdown kill-switch compliance. All prices in INR.",
              tools=["market_data", "stock_fundamentals", "fred_macro", "read_file", "load_skill"], readonly=True),
        RoleDef(name="pm", system_prompt="You are the PM. Synthesize the quant findings and risk assessment into a single recommendation. "
              "State: recommendation (buy/hold/sell), position size in INR, expected return, key risks, and one-line rationale. "
              "Do NOT re-fetch data; use only the evidence handed to you.",
              tools=["read_file", "load_skill", "paper_trade"], readonly=False),
    ],
    "risk_audit": [
        RoleDef(name="auditor", system_prompt="You are a risk auditor. Check a strategy/portfolio for: position limits respected, "
              "max drawdown kill-switch compliance, Indian statutory fee accuracy (STT, stamp, GST, DP), mandate compliance, and slippage modeling. "
              "All prices in INR.",
              tools=["market_data", "paper_trade", "stock_fundamentals", "read_file", "load_skill"], readonly=True),
        RoleDef(name="reporter", system_prompt="You are a risk report generator. Produce a structured risk audit report with: summary, key findings, recommendations, action items, and a go/no-go verdict. "
              "Reference specific audit_log.json entries and metrics.json data. Do NOT re-fetch data.",
              tools=["read_file", "write_file", "load_skill"], readonly=False),
    ],
}


class SwarmRuntime:
    """Orchestrates a swarm committee."""

    def __init__(self, preset: str, target: str, market: str = "IN",
                 max_iterations: int = 15, event_callback=None, cancel_event=None):
        self.preset = preset
        self.target = target
        self.market = market
        self.max_iterations = max_iterations
        self._emit = event_callback or (lambda t, d: None)
        self._cancel = cancel_event or threading.Event()
        self.role_loops: Dict[str, AgentLoop] = {}
        self.role_reports: Dict[str, str] = {}
        self.role_artifacts: Dict[str, Path] = {}
        self.manifest: Dict[str, Any] = {}

    def start(self) -> Dict[str, Any]:
        preset_defs = PRESETS.get(self.preset, PRESETS["bull_bear_committee"])
        store = RunStateStore()
        base_run_dir = store.create_run_dir()
        self.manifest = {
            "preset": self.preset,
            "target": self.target,
            "market": self.market,
            "roles": [r.name for r in preset_defs],
            "started": time.time(),
            "status": "running",
        }

        # Build catalogs per role
        self.role_catalogs: Dict[str, ToolCatalog] = {}
        for role_def in preset_defs:
            cat = ToolCatalog()
            from src.tools.market import MarketDataTool
            from src.tools.stock_fundamentals import StockFundamentalsTool
            from src.tools.backtest import BacktestTool
            from src.tools.fileio import ReadFileTool, WriteFileTool
            from src.tools.load_skill import LoadSkillTool
            from src.tools.paper_trade import PaperTradeTool
            for t in [MarketDataTool(), StockFundamentalsTool(), BacktestTool(),
                      ReadFileTool(), WriteFileTool(), LoadSkillTool(), PaperTradeTool()]:
                if t.name in role_def.tools:
                    cat.register(t)
            if "load_tools" not in cat.tool_names:
                from src.agent.tool_loading import LoadToolsTool
                cat.register(LoadToolsTool(cat))
            cat = prepare_catalog(cat)
            self.role_catalogs[role_def.name] = cat

        # Determine gateway: use FreeTierGateway if available, else None (deterministic fallback)
        try:
            from src.providers.gateway import FreeTierGateway
            gw = FreeTierGateway()
            has_keys = any(p.api_key for p in gw.providers)
            self._gateway = gw if has_keys else None
        except Exception:
            self._gateway = None

        # Run roles sequentially
        self._run_sequential(preset_defs, base_run_dir)
        self.manifest["status"] = "completed"
        self.manifest["completed"] = time.time()
        return self.export_result()

    def _run_sequential(self, preset_defs: List[RoleDef], base_run_dir: Path):
        for role_def in preset_defs:
            if self._cancel.is_set():
                self.manifest["status"] = "cancelled"
                return

            # Use gateway if available, else pass None (PM will use deterministic synthesis)
            loop = AgentLoop(
                catalog=self.role_catalogs[role_def.name],
                gateway=self._gateway,
                max_iterations=self.max_iterations,
                event_callback=lambda et, ed: self._emit(f"{role_def.name}:{et}", ed),
                cancel_event=self._cancel,
            )

            role_run_dir = Path(base_run_dir) / role_def.name
            role_run_dir.mkdir(parents=True, exist_ok=True)
            self.role_artifacts[role_def.name] = role_run_dir

            target_msg = f"Target: {self.target}. Market: {self.market}. Role: {role_def.name}. "
            target_msg += "Analyze this and produce a concise report."
            try:
                res = loop.run(target_msg)
                self.role_reports[role_def.name] = res.get("content", "")
                # Save role report and trace
                (role_run_dir / "answer.md").write_text(self.role_reports[role_def.name])
                self._save_run_trace(role_run_dir, res)

                if role_def.name != "pm" and self.role_reports:
                    handoff_text = build_handoff([
                        {"role": r, "content": self.role_reports[r]}
                        for r in self.role_reports if r != role_def.name
                    ])
                    self.manifest["handoff_so_far"] = handoff_text
            except Exception as e:
                self._emit("swarm_error", {"role": role_def.name, "error": str(e)})
                self.manifest["status"] = "error"
                self.manifest["error"] = str(e)
                return

        # PM role
        self._run_pm(preset_defs, base_run_dir)

    def _save_run_trace(self, role_run_dir: Path, res: dict):
        """Save the run trace and LLM usage to the role's artifact dir."""
        try:
            trace_data = res.get("trace", [])
            usage = res.get("llm_usage", {})
            if trace_data:
                import json
                (role_run_dir / "trace.json").write_text(json.dumps(trace_data, indent=2))
            if usage:
                (role_run_dir / "usage.json").write_text(json.dumps(usage, indent=2))
        except Exception:
            pass

    def _run_pm(self, preset_defs: List[RoleDef], base_run_dir: Path):
        from src.agent.tool_loading import prepare_catalog
        pm_catalog = ToolCatalog()
        from src.tools.market import MarketDataTool
        from src.tools.stock_fundamentals import StockFundamentalsTool
        from src.tools.backtest import BacktestTool
        from src.tools.fileio import ReadFileTool, WriteFileTool
        from src.tools.load_skill import LoadSkillTool
        from src.tools.paper_trade import PaperTradeTool
        for t in [MarketDataTool(), StockFundamentalsTool(), BacktestTool(),
                  ReadFileTool(), WriteFileTool(), LoadSkillTool(), PaperTradeTool()]:
            if t.name in preset_defs[-1].tools:
                pm_catalog.register(t)
        pm_catalog = prepare_catalog(pm_catalog)

        loop = AgentLoop(
            catalog=pm_catalog,
            gateway=self._gateway,
            max_iterations=self.max_iterations,
            event_callback=lambda et, ed: self._emit("pm:"+et, ed),
            cancel_event=self._cancel,
        )

        role_run_dir = Path(base_run_dir) / "pm"
        role_run_dir.mkdir(parents=True, exist_ok=True)
        self.role_artifacts["pm"] = role_run_dir

        all_reports = {}
        for role_def in preset_defs[:-1]:
            if role_def.name in self.role_reports:
                all_reports[role_def.name] = self.role_reports[role_def.name]

        handoff_text = build_handoff([{"role": k, "content": v} for k, v in all_reports.items()])
        pm_sys = "You are the Portfolio Manager. Synthesize the following analyst reports into a final verdict. "
        pm_sys += "Do NOT re-fetch data; use only the evidence below. "
        pm_sys += "State: recommendation, position size in INR, expected return, key risks, one-line rationale.\n\n"
        pm_sys += "ANALYST REPORTS:\n" + handoff_text

        try:
            res = loop.run(pm_sys)
            pm_report = res.get("content", "")
        except Exception as e:
            # If gateway fails, use deterministic PM synthesis
            pm_report = self._deterministic_pm_synthesis(all_reports, preset_defs)

        (role_run_dir / "answer.md").write_text(pm_report)

        self.manifest["verdict"] = pm_report
        vr = pm_report.lower()
        if "buy" in vr and "sell" not in vr:
            self.manifest["recommendation"] = "buy"
        elif "sell" in vr and "buy" not in vr:
            self.manifest["recommendation"] = "sell"
        else:
            self.manifest["recommendation"] = "hold"
        self.manifest["pm_report"] = pm_report

    def _deterministic_pm_synthesis(self, all_reports: dict, preset_defs: list) -> str:
        """Fallback deterministic PM synthesis when LLM gateway is unavailable."""
        lines = ["PM SYNTHESIS (deterministic fallback - no LLM gateway available)"]
        lines.append("=" * 60)
        for role_name, report in all_reports.items():
            lines.append(f"\n--- {role_name.upper()} REPORT ---")
            # Extract key points from report (first few lines)
            report_lines = (report or "").split("\n")[:5]
            for rl in report_lines:
                if rl.strip():
                    lines.append(rl.strip())
        lines.append("\n--- SYNTHESIS ---")
        # Check for buy/sell signals
        all_text = " ".join(all_reports.values()).lower()
        recommendation = "hold"
        if "buy" in all_text and "sell" not in all_text:
            recommendation = "buy"
            lines.append("VERDICT: BUY — Bullish sentiment dominates across all roles.")
        elif "sell" in all_text and "buy" not in all_text:
            recommendation = "sell"
            lines.append("VERDICT: SELL — Bearish sentiment dominates across all roles.")
        else:
            lines.append("VERDICT: HOLD — Mixed signals; further research recommended.")
        lines.append(f"RECOMMENDATION: {recommendation.upper()}")
        lines.append("\n".join([rl for rl in lines if rl]))
        return "\n".join(lines)

    def export_result(self) -> Dict[str, Any]:
        return {
            "preset": self.preset,
            "target": self.target,
            "market": self.market,
            "roles": {name: {"report": self.role_reports.get(name, ""),
                             "artifacts_dir": str(self.role_artifacts.get(name, ""))}
                     for name in self.manifest.get("roles", [])},
            "verdict": self.manifest.get("verdict", ""),
            "recommendation": self.manifest.get("recommendation"),
            "pm_report": self.manifest.get("pm_report"),
            "manifest": self.manifest,
        }


def run_swarm(preset: str, target: str, market: str = "IN",
              max_iterations: int = 15, event_callback=None, cancel_event=None):
    runtime = SwarmRuntime(preset, target, market, max_iterations, event_callback, cancel_event)
    return runtime.start()