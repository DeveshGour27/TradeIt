"""Deterministic offline defaults. Individual tests can supply narrower provider doubles."""

import numpy as np
import pandas as pd
import pytest
import yfinance as yf


class FixtureTicker:
    def __init__(self, symbol):
        self.symbol = symbol
        self.info = {"sector": "Fixture", "targetMeanPrice": 1610.0}

    def history(self, period="1mo", interval="1d"):
        prices = 1400 + np.sin(np.arange(100) / 5) * 80
        bars = pd.DataFrame(
            {"Open": prices, "High": prices + 2, "Low": prices - 2, "Close": prices, "Volume": 1000},
            index=pd.date_range("2025-01-01", periods=len(prices)),
        )
        return bars.tail(1) if period == "1d" else bars


@pytest.fixture(autouse=True)
def offline_services(monkeypatch, tmp_path):
    from src.tools import market, stock_fundamentals
    from src.workstation import market_service

    for key in ("GROQ_API_KEY", "MISTRAL_API_KEY", "OPENROUTER_API_KEY", "FRED_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(yf, "Ticker", FixtureTicker)
    monkeypatch.setattr(yf, "Search", lambda *args, **kwargs: None)
    monkeypatch.chdir(tmp_path)
    cache = tmp_path / "data" / "cache"
    cache.mkdir(parents=True)
    for module in (market, stock_fundamentals, market_service):
        monkeypatch.setattr(module, "CACHE_DIR", cache)
