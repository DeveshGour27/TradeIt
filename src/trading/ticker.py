"""NSE/BSE ticker normalization for yfinance."""
def normalize(symbol: str) -> str:
    s = symbol.strip().upper()
    if s.startswith("^") or s.endswith(".NS") or s.endswith(".BO"):
        return s
    # BSE 6-digit numeric codes
    if s.isdigit() and len(s) == 6:
        return f"{s}.BO"
    return f"{s}.NS"
