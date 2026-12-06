"""Compatibility facade re-exporting modular workstation & chatbot routers, schemas, and helpers."""
from __future__ import annotations

from src.chatbot.schemas import (
    AssistantConfirmRequest,
    AssistantNewThreadRequest,
    AssistantRenameRequest,
    AssistantSendRequest,
)
from src.swarm.runtime import PRESETS
from src.trading.paper_engine import PaperEngine
from src.workstation.backtest_builder import (
    _PRESET_STRATEGIES,
    _build_sandbox_backtest_code,
    _execute_draft_sandbox_run,
)
from src.workstation.market_service import (
    _MISSING_PRICE_CACHE,
    _PERIOD_BAR_LIMITS,
    CACHE_DIR,
    _clean_bars,
    _compute_series_indicators,
    _find_cached_bars,
    _latest_cached_prices,
    _run_live_signal,
    fetch_market_payload,
)
from src.workstation.routers import router
from src.workstation.schemas import (
    BacktestRunRequest,
    FeePreviewRequest,
    LiveSignalRequest,
    PaperOrderRequest,
    ResetWorkstationRequest,
    StrategyBuilderChatRequest,
    StrategyBuilderRenameRequest,
    StrategyBuilderRunRequest,
    StrategyBuilderSaveRequest,
)
from src.workstation.utils import (
    RUNS_DIR,
    _count_saved_runs,
    _is_finite,
    _read_csv_safe,
    _read_json_safe,
    _read_jsonl_safe,
    ensure_state_store,
    evaluate_chat_grounding,
    inspect_run_dir,
)

__all__ = [
    "AssistantConfirmRequest",
    "AssistantNewThreadRequest",
    "AssistantRenameRequest",
    "AssistantSendRequest",
    "BacktestRunRequest",
    "CACHE_DIR",
    "FeePreviewRequest",
    "LiveSignalRequest",
    "PRESETS",
    "PaperEngine",
    "PaperOrderRequest",
    "RUNS_DIR",
    "ResetWorkstationRequest",
    "StrategyBuilderChatRequest",
    "StrategyBuilderRenameRequest",
    "StrategyBuilderRunRequest",
    "StrategyBuilderSaveRequest",
    "_MISSING_PRICE_CACHE",
    "_PERIOD_BAR_LIMITS",
    "_PRESET_STRATEGIES",
    "_build_sandbox_backtest_code",
    "_clean_bars",
    "_compute_series_indicators",
    "_count_saved_runs",
    "_execute_draft_sandbox_run",
    "_find_cached_bars",
    "_is_finite",
    "_latest_cached_prices",
    "_read_csv_safe",
    "_read_json_safe",
    "_read_jsonl_safe",
    "_run_live_signal",
    "ensure_state_store",
    "evaluate_chat_grounding",
    "fetch_market_payload",
    "inspect_run_dir",
    "router",
]
