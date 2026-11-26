"""Universal NSE/BSE/Index/Global symbol catalog and search with live yfinance fallback."""
from __future__ import annotations

import time
from typing import Any

from src.trading.ticker import check_delisted, normalize

# Curated instant-lookup catalog: Nifty 50 + major NSE/BSE + Indian Indices + Global/Commodities
SYMBOL_CATALOG: list[dict[str, str]] = [
    # Indian Indices
    {"symbol": "^NSEI", "name": "NIFTY 50 Index", "exchange": "NSE Index", "sector": "Index"},
    {"symbol": "^NSEBANK", "name": "NIFTY Bank Index", "exchange": "NSE Index", "sector": "Index"},
    {"symbol": "^BSESN", "name": "S&P BSE SENSEX", "exchange": "BSE Index", "sector": "Index"},
    {"symbol": "^CNXIT", "name": "NIFTY IT Index", "exchange": "NSE Index", "sector": "Index"},
    {"symbol": "^INDIAVIX", "name": "India VIX Volatility", "exchange": "NSE Index", "sector": "Index"},
    # Nifty 50 & Large Cap NSE
    {"symbol": "RELIANCE.NS", "name": "Reliance Industries Ltd", "exchange": "NSE", "sector": "Energy"},
    {"symbol": "TCS.NS", "name": "Tata Consultancy Services Ltd", "exchange": "NSE", "sector": "IT Services"},
    {"symbol": "HDFCBANK.NS", "name": "HDFC Bank Ltd", "exchange": "NSE", "sector": "Financial Services"},
    {"symbol": "INFY.NS", "name": "Infosys Ltd", "exchange": "NSE", "sector": "IT Services"},
    {"symbol": "ICICIBANK.NS", "name": "ICICI Bank Ltd", "exchange": "NSE", "sector": "Financial Services"},
    {"symbol": "BHARTIARTL.NS", "name": "Bharti Airtel Ltd", "exchange": "NSE", "sector": "Telecom"},
    {"symbol": "SBIN.NS", "name": "State Bank of India", "exchange": "NSE", "sector": "Financial Services"},
    {"symbol": "ITC.NS", "name": "ITC Ltd", "exchange": "NSE", "sector": "FMCG"},
    {"symbol": "LT.NS", "name": "Larsen & Toubro Ltd", "exchange": "NSE", "sector": "Industrials"},
    {"symbol": "HINDUNILVR.NS", "name": "Hindustan Unilever Ltd", "exchange": "NSE", "sector": "FMCG"},
    {"symbol": "KOTAKBANK.NS", "name": "Kotak Mahindra Bank Ltd", "exchange": "NSE", "sector": "Financial Services"},
    {"symbol": "AXISBANK.NS", "name": "Axis Bank Ltd", "exchange": "NSE", "sector": "Financial Services"},
    {"symbol": "BAJFINANCE.NS", "name": "Bajaj Finance Ltd", "exchange": "NSE", "sector": "Financial Services"},
    {"symbol": "BAJAJFINSV.NS", "name": "Bajaj Finserv Ltd", "exchange": "NSE", "sector": "Financial Services"},
    {"symbol": "MARUTI.NS", "name": "Maruti Suzuki India Ltd", "exchange": "NSE", "sector": "Automobile"},
    {"symbol": "M&M.NS", "name": "Mahindra & Mahindra Ltd", "exchange": "NSE", "sector": "Automobile"},
    {"symbol": "TATAMOTORS.NS", "name": "Tata Motors Ltd", "exchange": "NSE", "sector": "Automobile"},
    {"symbol": "TATASTEEL.NS", "name": "Tata Steel Ltd", "exchange": "NSE", "sector": "Metals"},
    {"symbol": "TATAPOWER.NS", "name": "Tata Power Company Ltd", "exchange": "NSE", "sector": "Utilities"},
    {"symbol": "TATACONSUM.NS", "name": "Tata Consumer Products Ltd", "exchange": "NSE", "sector": "FMCG"},
    {"symbol": "SUNPHARMA.NS", "name": "Sun Pharmaceutical Industries", "exchange": "NSE", "sector": "Pharma"},
    {"symbol": "WIPRO.NS", "name": "Wipro Ltd", "exchange": "NSE", "sector": "IT Services"},
    {"symbol": "HCLTECH.NS", "name": "HCL Technologies Ltd", "exchange": "NSE", "sector": "IT Services"},
    {"symbol": "TECHM.NS", "name": "Tech Mahindra Ltd", "exchange": "NSE", "sector": "IT Services"},
    {"symbol": "LTIM.NS", "name": "LTIMindtree Ltd", "exchange": "NSE", "sector": "IT Services"},
    {"symbol": "TITAN.NS", "name": "Titan Company Ltd", "exchange": "NSE", "sector": "Consumer"},
    {"symbol": "ASIANPAINT.NS", "name": "Asian Paints Ltd", "exchange": "NSE", "sector": "Consumer"},
    {"symbol": "ULTRACEMCO.NS", "name": "UltraTech Cement Ltd", "exchange": "NSE", "sector": "Materials"},
    {"symbol": "NTPC.NS", "name": "NTPC Ltd", "exchange": "NSE", "sector": "Utilities"},
    {"symbol": "POWERGRID.NS", "name": "Power Grid Corp of India", "exchange": "NSE", "sector": "Utilities"},
    {"symbol": "ONGC.NS", "name": "Oil & Natural Gas Corp", "exchange": "NSE", "sector": "Energy"},
    {"symbol": "COALINDIA.NS", "name": "Coal India Ltd", "exchange": "NSE", "sector": "Energy"},
    {"symbol": "ADANIENT.NS", "name": "Adani Enterprises Ltd", "exchange": "NSE", "sector": "Conglomerate"},
    {"symbol": "ADANIPORTS.NS", "name": "Adani Ports & SEZ Ltd", "exchange": "NSE", "sector": "Industrials"},
    {"symbol": "JSWSTEEL.NS", "name": "JSW Steel Ltd", "exchange": "NSE", "sector": "Metals"},
    {"symbol": "HINDALCO.NS", "name": "Hindalco Industries Ltd", "exchange": "NSE", "sector": "Metals"},
    {"symbol": "DRREDDY.NS", "name": "Dr. Reddy's Laboratories", "exchange": "NSE", "sector": "Pharma"},
    {"symbol": "CIPLA.NS", "name": "Cipla Ltd", "exchange": "NSE", "sector": "Pharma"},
    {"symbol": "APOLLOHOSP.NS", "name": "Apollo Hospitals Enterprise", "exchange": "NSE", "sector": "Healthcare"},
    {"symbol": "NESTLEIND.NS", "name": "Nestle India Ltd", "exchange": "NSE", "sector": "FMCG"},
    {"symbol": "BRITANNIA.NS", "name": "Britannia Industries Ltd", "exchange": "NSE", "sector": "FMCG"},
    {"symbol": "INDUSINDBK.NS", "name": "IndusInd Bank Ltd", "exchange": "NSE", "sector": "Financial Services"},
    {"symbol": "SBILIFE.NS", "name": "SBI Life Insurance Co Ltd", "exchange": "NSE", "sector": "Financial Services"},
    {"symbol": "HDFCLIFE.NS", "name": "HDFC Life Insurance Co Ltd", "exchange": "NSE", "sector": "Financial Services"},
    {"symbol": "GRASIM.NS", "name": "Grasim Industries Ltd", "exchange": "NSE", "sector": "Materials"},
    {"symbol": "EICHERMOT.NS", "name": "Eicher Motors Ltd", "exchange": "NSE", "sector": "Automobile"},
    {"symbol": "HEROMOTOCO.NS", "name": "Hero MotoCorp Ltd", "exchange": "NSE", "sector": "Automobile"},
    {"symbol": "TRENT.NS", "name": "Trent Ltd", "exchange": "NSE", "sector": "Retail"},
    {"symbol": "BEL.NS", "name": "Bharat Electronics Ltd", "exchange": "NSE", "sector": "Defense"},
    {"symbol": "HAL.NS", "name": "Hindustan Aeronautics Ltd", "exchange": "NSE", "sector": "Defense"},
    {"symbol": "ZOMATO.NS", "name": "Zomato Ltd (Eternal)", "exchange": "NSE", "sector": "Consumer Tech"},
    {"symbol": "DLF.NS", "name": "DLF Ltd", "exchange": "NSE", "sector": "Real Estate"},
    {"symbol": "INDIGO.NS", "name": "InterGlobe Aviation (IndiGo)", "exchange": "NSE", "sector": "Aviation"},
    # BSE Equities (Yahoo uses <NAME>.BO; map 6-digit scrip codes transparently)
    {"symbol": "RELIANCE.BO", "name": "Reliance Industries (BSE: 500325)", "exchange": "BSE", "sector": "Energy"},
    {"symbol": "TCS.BO", "name": "TCS (BSE: 532540)", "exchange": "BSE", "sector": "IT Services"},
    {"symbol": "HDFCBANK.BO", "name": "HDFC Bank (BSE: 500180)", "exchange": "BSE", "sector": "Financial Services"},
    {"symbol": "INFY.BO", "name": "Infosys (BSE: 500209)", "exchange": "BSE", "sector": "IT Services"},
    {"symbol": "SBIN.BO", "name": "State Bank of India (BSE: 500112)", "exchange": "BSE", "sector": "Financial Services"},
    # Global Equities & Commodities
    {"symbol": "AAPL", "name": "Apple Inc.", "exchange": "NASDAQ", "sector": "Technology"},
    {"symbol": "NVDA", "name": "NVIDIA Corporation", "exchange": "NASDAQ", "sector": "Semiconductors"},
    {"symbol": "MSFT", "name": "Microsoft Corporation", "exchange": "NASDAQ", "sector": "Technology"},
    {"symbol": "GOOGL", "name": "Alphabet Inc.", "exchange": "NASDAQ", "sector": "Technology"},
    {"symbol": "AMZN", "name": "Amazon.com Inc.", "exchange": "NASDAQ", "sector": "Consumer Tech"},
    {"symbol": "TSLA", "name": "Tesla Inc.", "exchange": "NASDAQ", "sector": "Automobile"},
    {"symbol": "META", "name": "Meta Platforms Inc.", "exchange": "NASDAQ", "sector": "Technology"},
    {"symbol": "SPY", "name": "SPDR S&P 500 ETF Trust", "exchange": "NYSE Arca", "sector": "ETF"},
    {"symbol": "QQQ", "name": "Invesco QQQ Trust", "exchange": "NASDAQ", "sector": "ETF"},
    {"symbol": "GC=F", "name": "Gold Futures", "exchange": "COMEX", "sector": "Commodity"},
    {"symbol": "CL=F", "name": "WTI Crude Oil Futures", "exchange": "NYMEX", "sector": "Commodity"},
    {"symbol": "BTC-USD", "name": "Bitcoin USD", "exchange": "Crypto", "sector": "Digital Asset"},
]

BSE_SCRIP_TO_YAHOO: dict[str, str] = {
    "500325.BO": "RELIANCE.BO",
    "532540.BO": "TCS.BO",
    "500180.BO": "HDFCBANK.BO",
    "500209.BO": "INFY.BO",
    "500112.BO": "SBIN.BO",
    "532174.BO": "ICICIBANK.BO",
    "500875.BO": "ITC.BO",
    "500510.BO": "LT.BO",
    "532454.BO": "BHARTIARTL.BO",
    "500696.BO": "HINDUNILVR.BO",
    "500247.BO": "KOTAKBANK.BO",
    "532215.BO": "AXISBANK.BO",
    "500034.BO": "BAJFINANCE.BO",
    "532978.BO": "BAJAJFINSV.BO",
    "532500.BO": "MARUTI.BO",
    "500520.BO": "M&M.BO",
    "500570.BO": "TATAMOTORS.BO",
    "500470.BO": "TATASTEEL.BO",
    "500400.BO": "TATAPOWER.BO",
    "500800.BO": "TATACONSUM.BO",
    "524715.BO": "SUNPHARMA.BO",
    "507685.BO": "WIPRO.BO",
    "532281.BO": "HCLTECH.BO",
    "532755.BO": "TECHM.BO",
    "500114.BO": "TITAN.BO",
    "500820.BO": "ASIANPAINT.BO",
    "532538.BO": "ULTRACEMCO.BO",
    "532555.BO": "NTPC.BO",
    "532898.BO": "POWERGRID.BO",
    "500312.BO": "ONGC.BO",
    "533278.BO": "COALINDIA.BO",
    "512599.BO": "ADANIENT.BO",
    "532921.BO": "ADANIPORTS.BO",
    "500228.BO": "JSWSTEEL.BO",
    "500440.BO": "HINDALCO.BO",
    "500124.BO": "DRREDDY.BO",
    "500087.BO": "CIPLA.BO",
    "508869.BO": "APOLLOHOSP.BO",
    "500790.BO": "NESTLEIND.BO",
    "500825.BO": "BRITANNIA.BO",
    "543320.BO": "ZOMATO.BO",
}


def resolve_bse_alias(symbol: str) -> str:
    """Resolve numeric BSE scrip codes (e.g. 500180.BO) to Yahoo BSE tickers (HDFCBANK.BO)."""
    s = (symbol or "").strip().upper()
    if s in BSE_SCRIP_TO_YAHOO:
        return BSE_SCRIP_TO_YAHOO[s]
    if f"{s}.BO" in BSE_SCRIP_TO_YAHOO:
        return BSE_SCRIP_TO_YAHOO[f"{s}.BO"]
    return s

_REMOTE_SEARCH_CACHE: dict[str, tuple[float, list[dict[str, str]]]] = {}
_REMOTE_CACHE_TTL = 600.0


def _remote_yfinance_search(query: str, max_results: int = 8) -> list[dict[str, str]]:
    now = time.time()
    qkey = query.upper()
    cached = _REMOTE_SEARCH_CACHE.get(qkey)
    if cached and (now - cached[0]) < _REMOTE_CACHE_TTL:
        return cached[1]

    results: list[dict[str, str]] = []
    try:
        import yfinance as yf

        search = yf.Search(query, max_results=max_results)
        quotes = getattr(search, "quotes", None) or []
        for q in quotes:
            sym = str(q.get("symbol") or "").strip().upper()
            if not sym or sym in ("HDFC.NS", "HDFC.BO", "HDFC"):
                continue
            name = str(q.get("shortname") or q.get("longname") or sym).strip()
            exch = str(q.get("exchDisp") or q.get("exchange") or "").strip()
            sector = str(q.get("sectorDisp") or q.get("quoteType") or "Equity").strip()
            results.append({"symbol": sym, "name": name, "exchange": exch, "sector": sector})
    except Exception:
        pass

    _REMOTE_SEARCH_CACHE[qkey] = (now, results)
    return results


def search_symbols(query: str, limit: int = 12, allow_remote: bool = True) -> dict[str, Any]:
    """Search NSE, BSE, Indices, and Global tickers with delisted-ticker guidance."""
    raw = (query or "").strip()
    q_up = raw.upper()
    guidance = check_delisted(q_up)

    if not raw:
        return {
            "query": raw,
            "guidance": None,
            "results": SYMBOL_CATALOG[:limit],
            "count": min(limit, len(SYMBOL_CATALOG)),
        }

    # If user searched HDFC, steer search toward HDFCBANK
    effective_q = "HDFCBANK" if guidance else q_up
    scored: list[tuple[int, dict[str, str]]] = []
    seen: set[str] = set()

    for item in SYMBOL_CATALOG:
        sym = item["symbol"].upper()
        name = item["name"].upper()
        base = sym.replace(".NS", "").replace(".BO", "")
        score = 0
        if sym == effective_q or base == effective_q:
            score = 100
        elif sym.startswith(effective_q) or base.startswith(effective_q):
            score = 80
        elif effective_q in base:
            score = 60
        elif effective_q in name:
            score = 45
        if score > 0:
            scored.append((score, item))
            seen.add(sym)

    scored.sort(key=lambda x: (-x[0], x[1]["symbol"]))
    results = [item for _, item in scored[:limit]]

    # Remote yfinance fallback for any of the ~2,200+ NSE, ~5,400+ BSE, or global tickers
    if allow_remote and len(results) < limit and len(raw) >= 2 and not guidance:
        for item in _remote_yfinance_search(raw, max_results=limit):
            sym = item["symbol"].upper()
            if sym not in seen:
                seen.add(sym)
                results.append(item)
                if len(results) >= limit:
                    break

    # Direct normalized fallback if user typed a valid ticker code not yet in results
    if not results and not guidance:
        try:
            norm = normalize(raw)
            if norm not in seen:
                exch = "BSE" if norm.endswith(".BO") else "NSE" if norm.endswith(".NS") else "Global"
                results.append({
                    "symbol": norm,
                    "name": f"{norm} (Direct Lookup)",
                    "exchange": exch,
                    "sector": "Custom",
                })
        except ValueError:
            pass

    return {
        "query": raw,
        "guidance": guidance,
        "results": results[:limit],
        "count": len(results[:limit]),
    }
