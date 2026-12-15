"""Aggregated domain routers for TradeIt workstation endpoints."""
from fastapi import APIRouter

from src.workstation.routers import backtest, market, portfolio, replay, reset, strategy_builder

router = APIRouter(prefix="/api", tags=["workstation"])
router.include_router(market.router)
router.include_router(replay.router)
router.include_router(portfolio.router)
router.include_router(backtest.router)
router.include_router(strategy_builder.router)
router.include_router(reset.router)
