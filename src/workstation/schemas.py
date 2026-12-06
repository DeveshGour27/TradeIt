"""Pydantic request schemas for TradeIt workstation endpoints."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class FeePreviewRequest(BaseModel):
    symbol: str = "RELIANCE"
    side: str = "BUY"
    qty: int = Field(default=10, ge=1, le=1000000)
    price: float = Field(default=0.0, ge=0.0)
    product: str = "DELIVERY"
    slippage_bps: int = Field(default=5, ge=0, le=500)


class PaperOrderRequest(BaseModel):
    symbol: str
    side: str = "BUY"
    qty: int = Field(ge=1, le=1000000)
    price: float = Field(default=0.0, ge=0.0)
    product: str = "DELIVERY"


class BacktestRunRequest(BaseModel):
    strategy: str = "momentum"
    symbol: str = "RELIANCE"
    period: str = "6mo"
    product: str = "DELIVERY"
    capital: float = Field(default=100000.0, gt=0.0)
    qty: int = Field(default=10, ge=0, le=100000)
    auto_size: bool = False


class ResetWorkstationRequest(BaseModel):
    confirm: str = ""


class LiveSignalRequest(BaseModel):
    symbol: str = "RELIANCE.NS"
    period: str = "1d"
    interval: str | None = None
    refresh: bool = True


class StrategyBuilderChatRequest(BaseModel):
    session_id: str | None = None
    message: str
    symbol: str = "RELIANCE.NS"
    period: str = "1y"
    active_run_id: str | None = None
    draft_override: dict[str, Any] | None = None


class StrategyBuilderRunRequest(BaseModel):
    session_id: str | None = None
    draft: dict[str, Any]
    symbol: str = "RELIANCE.NS"
    period: str = "1y"
    product: str = "DELIVERY"
    capital: float = Field(default=100000.0, gt=0.0)


class StrategyBuilderSaveRequest(BaseModel):
    session_id: str | None = None
    draft: dict[str, Any]


class StrategyBuilderRenameRequest(BaseModel):
    title: str
