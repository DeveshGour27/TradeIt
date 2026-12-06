"""Agentic Workstation Chatbot package (routers, SQLite store, schemas & tools)."""
from src.providers.gateway import FreeTierGateway
from src.tools.web_search import WebSearchTool
from src.trading.paper_engine import PaperEngine

from src.chatbot.agent import confirm_assistant_action, run_assistant_turn
from src.chatbot.router import router
from src.chatbot.schemas import (
    AssistantConfirmRequest,
    AssistantNewThreadRequest,
    AssistantRenameRequest,
    AssistantSendRequest,
    OrderProposalModel,
    StrategyProposalModel,
)
from src.chatbot.store import (
    ASSISTANT_DB_PATH,
    create_new_assistant_thread,
    delete_assistant_thread,
    get_assistant_thread,
    get_or_create_assistant_thread,
    list_assistant_threads,
    persist_assistant_thread,
    rename_assistant_thread,
)
from src.chatbot.tools import _RegisterStrategyTool, _TurnContext

__all__ = [
    "ASSISTANT_DB_PATH",
    "AssistantConfirmRequest",
    "AssistantNewThreadRequest",
    "AssistantRenameRequest",
    "AssistantSendRequest",
    "FreeTierGateway",
    "OrderProposalModel",
    "PaperEngine",
    "StrategyProposalModel",
    "WebSearchTool",
    "_RegisterStrategyTool",
    "_TurnContext",
    "confirm_assistant_action",
    "create_new_assistant_thread",
    "delete_assistant_thread",
    "get_assistant_thread",
    "get_or_create_assistant_thread",
    "list_assistant_threads",
    "persist_assistant_thread",
    "rename_assistant_thread",
    "router",
    "run_assistant_turn",
]
