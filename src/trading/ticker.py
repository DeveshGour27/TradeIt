"""NSE/BSE/Global ticker normalization and delisted-ticker guard for yfinance."""

DELISTED_REDIRECTS: dict[str, tuple[str, str]] = {
    "HDFC": ("HDFCBANK.NS", "HDFC.NS was delisted following the July 2023 HDFC–HDFC Bank merger. Use HDFCBANK.NS instead."),
    "HDFC.NS": ("HDFCBANK.NS", "HDFC.NS was delisted following the July 2023 HDFC–HDFC Bank merger. Use HDFCBANK.NS instead."),
    "HDFC.BO": ("HDFCBANK.BO", "HDFC.BO was delisted following the July 2023 HDFC–HDFC Bank merger. Use HDFCBANK.BO instead."),
}

KNOWN_GLOBAL_TICKERS: set[str] = {
    "AAPL", "MSFT", "NVDA", "GOOGL", "GOOG", "AMZN", "META", "TSLA",
    "NFLX", "AMD", "INTC", "AVGO", "ORCL", "CRM", "ADBE", "PYPL",
    "SPY", "QQQ", "DIA", "IWM", "VTI", "VOO", "JPM", "BAC", "GS",
    "DIS", "KO", "PEP", "WMT", "COST", "NKE", "MCD", "BA", "UBER",
}


def check_delisted(symbol: str) -> str | None:
    """Return a guidance message if the symbol is known-delisted, else None."""
    s = (symbol or "").strip().upper()
    entry = DELISTED_REDIRECTS.get(s)
    return entry[1] if entry else None


def normalize(symbol: str) -> str:
    s = (symbol or "").strip().upper()
    if s in DELISTED_REDIRECTS:
        raise ValueError(DELISTED_REDIRECTS[s][1])
    if s.startswith("^") or s.endswith(".NS") or s.endswith(".BO") or "=" in s or "-" in s or "." in s:
        return s
    if s in KNOWN_GLOBAL_TICKERS:
        return s
    # BSE 6-digit numeric codes
    if s.isdigit() and len(s) == 6:
        return f"{s}.BO"
    return f"{s}.NS"
