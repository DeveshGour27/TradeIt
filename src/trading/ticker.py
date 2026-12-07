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


INDEX_ALIASES: dict[str, str] = {
    "NIFTY": "^NSEI",
    "NIFTY50": "^NSEI",
    "NIFTY 50": "^NSEI",
    "NIFTY.NS": "^NSEI",
    "SENSEX": "^BSESN",
    "BSE SENSEX": "^BSESN",
    "SENSEX.NS": "^BSESN",
    "SENSEX.BO": "^BSESN",
    "BANKNIFTY": "^NSEBANK",
    "NIFTY BANK": "^NSEBANK",
    "BANKNIFTY.NS": "^NSEBANK",
    "INDIAVIX": "^INDIAVIX",
    "INDIA VIX": "^INDIAVIX",
    "VIX": "^INDIAVIX",
    "INDIAVIX.NS": "^INDIAVIX",
    "NIFTYIT": "^CNXIT",
    "NIFTY IT": "^CNXIT",
    "CNXIT": "^CNXIT",
    "CNXIT.NS": "^CNXIT",
}


def check_delisted(symbol: str) -> str | None:
    """Return a guidance message if the symbol is known-delisted, else None."""
    s = (symbol or "").strip().upper()
    entry = DELISTED_REDIRECTS.get(s)
    return entry[1] if entry else None


def normalize(symbol: str) -> str:
    s = " ".join((symbol or "").strip().upper().split())
    if s in DELISTED_REDIRECTS:
        raise ValueError(DELISTED_REDIRECTS[s][1])
    if s in INDEX_ALIASES:
        return INDEX_ALIASES[s]
    if s.startswith("^") or s.endswith(".NS") or s.endswith(".BO") or "=" in s or "-" in s or "." in s:
        return s
    if s in KNOWN_GLOBAL_TICKERS:
        return s
    # BSE 6-digit numeric codes
    if s.isdigit() and len(s) == 6:
        return f"{s}.BO"
    return f"{s}.NS"
