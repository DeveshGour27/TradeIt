"""Pydantic request and proposal models for the Agentic Workstation Chatbot."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class AssistantNewThreadRequest(BaseModel):
    symbol: str = ""
    period: str = "6mo"


class AssistantRenameRequest(BaseModel):
    title: str


class AssistantSendRequest(BaseModel):
    portfolio_mode: bool = False
    progress_id: str | None = Field(default=None, pattern=r"^[a-f0-9-]{32,36}$")
    session_id: str | None = None
    message: str
    symbol: str = ""
    period: str = "6mo"


class AssistantConfirmRequest(BaseModel):
    session_id: str
    action_type: Literal["register_strategy", "execute_order", "dismiss_proposal"]
    proposal_id: str = ""


class StrategyProposalModel(BaseModel):
    """Pydantic-validated custom strategy proposal awaiting explicit confirmation."""

    proposal_id: str
    slug: str
    name: str
    description: str
    entry_rules: list[str] = Field(default_factory=list)
    exit_rules: list[str] = Field(default_factory=list)
    stop_loss_pct: float = Field(default=2.0, ge=0.1, le=50.0)
    indicators: list[str] = Field(default_factory=list)
    unsupported_indicators: list[str] = Field(default_factory=list)
    parameters: dict[str, Any] = Field(default_factory=dict)
    already_in_catalog: bool = False
    matching_slug: str | None = None
    ast_safe: bool = True
    ast_violations: list[str] = Field(default_factory=list)
    draft: dict[str, Any] = Field(default_factory=dict)
    status: Literal["awaiting_confirmation", "added", "dismissed"] = "awaiting_confirmation"


class OrderProposalModel(BaseModel):
    """Pydantic-validated paper order draft awaiting explicit user confirmation."""

    proposal_id: str
    symbol: str
    side: Literal["BUY", "SELL"]
    qty: int = Field(gt=0)
    price: float = Field(ge=0.0)
    product: Literal["DELIVERY", "INTRADAY"] = "DELIVERY"
    turnover: float
    total_fees: float
    net_cash_impact: float
    holding_qty: float = 0.0
    cash_available: float = 0.0
    status: Literal["awaiting_confirmation", "executed", "dismissed"] = "awaiting_confirmation"
