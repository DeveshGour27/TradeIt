"""SQLite persistence, auto-titling & empty-thread cleanup for chatbot sessions."""
from __future__ import annotations

import json
import re
import sqlite3
import sys
import time
import uuid
from pathlib import Path
from typing import Any

from src.trading.ticker import normalize as normalize_ticker

ASSISTANT_DB_PATH = Path("data/assistant_chats.db")

_TICKER_IGNORE = {
    "NSE", "BSE", "RSI", "SMA", "DMA", "EMA", "MACD", "NAV", "MTM", "INR", "USD",
    "BUY", "SELL", "HOLD", "STOP", "LOSS", "AST", "JSON", "API", "SQL", "PE", "PB", "ROE",
    "AI", "PM", "LLM", "PDF", "CSV", "ETF", "SEBI", "RBI", "GDP", "IPO", "FII", "DII",
    "OK", "US", "UK", "IT", "CEO", "CFO", "FY", "YOY", "QOQ", "ATR", "ADX", "CNC", "MIS",
}


def extract_tickers(message: str, default_sym: str = "") -> list[str]:
    """Extract normalized ticker symbols (including Indian indices) from user text."""
    text = message or ""
    found: list[str] = []
    for phrase in re.findall(r"\b(?:NIFTY\s+50|BSE\s+SENSEX|NIFTY\s+BANK|INDIA\s+VIX|NIFTY\s+IT)\b", text, re.I):
        norm = normalize_ticker(phrase)
        if norm and norm not in found:
            found.append(norm)
    candidates = re.findall(r"\b([A-Z]{2,12}(?:\.NS|\.BO)?|\^[A-Z]{3,10}|[0-9]{6}\.BO)\b", text)
    for raw in candidates:
        if raw in _TICKER_IGNORE:
            continue
        norm = normalize_ticker(raw)
        if norm and norm not in found:
            found.append(norm)
    if not found and default_sym:
        found.append(normalize_ticker(default_sym))
    return found[:4]


def _chatbot_override(name: str, default: Any) -> Any:
    """Resolve runtime/test patches applied onto `src.chatbot` facade."""
    mod = sys.modules.get("src.chatbot")
    if mod is not None and hasattr(mod, name):
        return getattr(mod, name)
    return default


def _db_conn() -> sqlite3.Connection:
    db_path = Path(_chatbot_override("ASSISTANT_DB_PATH", ASSISTANT_DB_PATH))
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute(
        """CREATE TABLE IF NOT EXISTS assistant_threads (
            session_id TEXT PRIMARY KEY,
            title TEXT,
            symbol TEXT,
            period TEXT,
            messages_json TEXT,
            pending_strategy_json TEXT,
            pending_order_json TEXT,
            last_run_id TEXT,
            title_locked INTEGER DEFAULT 0,
            created_at REAL,
            updated_at REAL
        )"""
    )
    cols = {r[1] for r in conn.execute("PRAGMA table_info(assistant_threads)").fetchall()}
    if "title_locked" not in cols:
        conn.execute("ALTER TABLE assistant_threads ADD COLUMN title_locked INTEGER DEFAULT 0")
    conn.commit()
    return conn


def generate_context_title(sess: dict[str, Any]) -> str:
    """Generate a concise, context-aware title from the first user prompt or proposal."""
    pending = sess.get("pending_strategy")
    if isinstance(pending, dict) and pending.get("name"):
        return f"Strategy: {pending['name']}"[:48]

    first_user_msg = ""
    for m in sess.get("messages") or []:
        if isinstance(m, dict) and m.get("role") == "user":
            first_user_msg = str(m.get("content") or "").strip()
            if first_user_msg:
                break

    if not first_user_msg:
        return "New Chat"

    low = first_user_msg.lower()
    ord_m = re.search(r"\b(buy|sell)\s+(\d+)\s+(?:shares\s+of\s+)?([A-Za-z0-9.\^]+)", first_user_msg, re.I)
    if ord_m:
        sym = normalize_ticker(ord_m.group(3))
        return f"Order: {ord_m.group(1).upper()} {ord_m.group(2)} {sym}"[:48]

    syms = extract_tickers(first_user_msg)
    if re.search(r"\b(backtest|time[- ]?machine)\b", low):
        target = syms[0] if syms else "Strategy"
        return f"Backtest: {target}"[:48]

    if len(syms) >= 2:
        sep = " vs " if (" vs " in low or "compare" in low) else " & "
        return f"{syms[0]}{sep}{syms[1]}"[:48]

    if len(syms) == 1:
        if re.search(r"\b(news|earnings|headline|catalyst)\b", low):
            return f"{syms[0]} News"[:48]
        return f"{syms[0]} Analysis"[:48]

    if re.search(r"\b(list|show|what|which|available)\b.*\b(strateg\w*|catalog|dropdown)\b", low):
        return "Backtest Strategy Catalog"

    if re.search(r"\b(portfolio|cash|nav|position|holding|drawdown|risk|audit|fee|ledger)\b", low):
        return "Portfolio & Risk Check"

    cleaned = re.sub(
        r"^(please|can you|could you|tell me about|tell me|what is|what are|how do|how does|explain|search latest|search)\s+",
        "",
        first_user_msg,
        flags=re.I,
    ).strip(" ?!.")
    if not cleaned:
        cleaned = first_user_msg
    title = cleaned[0].upper() + cleaned[1:]
    return (title[:44] + "…") if len(title) > 44 else title


def _derive_title(sess: dict[str, Any]) -> str:
    return generate_context_title(sess)


def _row_to_thread(row: sqlite3.Row) -> dict[str, Any]:
    def _loads(raw: Any, fallback: Any) -> Any:
        try:
            return json.loads(raw) if raw else fallback
        except Exception:
            return fallback

    keys = row.keys()
    return {
        "session_id": str(row["session_id"]),
        "title": str(row["title"] or ""),
        "symbol": str(row["symbol"] or ""),
        "period": str(row["period"] or "6mo"),
        "messages": _loads(row["messages_json"], []),
        "pending_strategy": _loads(row["pending_strategy_json"], None),
        "pending_order": _loads(row["pending_order_json"], None),
        "last_run_id": row["last_run_id"],
        "title_locked": bool(row["title_locked"]) if "title_locked" in keys else False,
        "created_at": float(row["created_at"] or time.time()),
        "updated_at": float(row["updated_at"] or time.time()),
    }


def persist_assistant_thread(sess: dict[str, Any]) -> None:
    sid = str(sess.get("session_id") or "").strip()
    if not sid:
        return
    now = time.time()
    sess.setdefault("created_at", now)
    sess["updated_at"] = now

    msgs = sess.get("messages") or []
    has_user_msg = any(isinstance(m, dict) and m.get("role") == "user" for m in msgs)
    cur_title = str(sess.get("title") or "").strip()
    is_default_title = not cur_title or cur_title == "New Chat" or cur_title.startswith("Chat ")
    if has_user_msg and not sess.get("title_locked") and is_default_title:
        sess["title"] = generate_context_title(sess)
        sess["title_locked"] = True

    conn = _db_conn()
    try:
        with conn:
            conn.execute(
                """INSERT OR REPLACE INTO assistant_threads
                   (session_id, title, symbol, period, messages_json, pending_strategy_json, pending_order_json, last_run_id, title_locked, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    sid,
                    str(sess.get("title") or "New Chat"),
                    str(sess.get("symbol") or ""),
                    str(sess.get("period") or "6mo"),
                    json.dumps(msgs, default=str),
                    json.dumps(sess.get("pending_strategy"), default=str) if sess.get("pending_strategy") else None,
                    json.dumps(sess.get("pending_order"), default=str) if sess.get("pending_order") else None,
                    sess.get("last_run_id"),
                    1 if sess.get("title_locked") else 0,
                    float(sess.get("created_at") or now),
                    float(sess.get("updated_at") or now),
                ),
            )
    finally:
        conn.close()


def list_assistant_threads(limit: int = 30) -> list[dict[str, Any]]:
    """Return non-empty saved assistant chat sessions ordered newest-first."""
    conn = _db_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM assistant_threads ORDER BY updated_at DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
    finally:
        conn.close()
    out: list[dict[str, Any]] = []
    for row in rows:
        sess = _row_to_thread(row)
        msgs = sess.get("messages") or []
        if not msgs:
            continue
        out.append({
            "session_id": sess["session_id"],
            "title": sess["title"] or generate_context_title(sess),
            "symbol": sess["symbol"],
            "period": sess["period"],
            "message_count": len(msgs),
            "has_pending_strategy": bool(
                isinstance(sess.get("pending_strategy"), dict)
                and sess["pending_strategy"].get("status") == "awaiting_confirmation"
            ),
            "created_at": sess["created_at"],
            "updated_at": sess["updated_at"],
        })
    return out


def get_assistant_thread(session_id: str) -> dict[str, Any] | None:
    sid = (session_id or "").strip()
    if not sid:
        return None
    conn = _db_conn()
    try:
        row = conn.execute("SELECT * FROM assistant_threads WHERE session_id=?", (sid,)).fetchone()
    finally:
        conn.close()
    return _row_to_thread(row) if row else None


def get_or_create_assistant_thread(session_id: str | None = None, symbol: str = "", period: str = "6mo") -> dict[str, Any]:
    sid = (session_id or "").strip() or f"chat_{uuid.uuid4().hex[:10]}"
    existing = get_assistant_thread(sid)
    if existing is not None:
        return existing
    now = time.time()
    norm_sym = normalize_ticker(symbol) if symbol else ""
    return {
        "session_id": sid,
        "title": "New Chat",
        "symbol": norm_sym,
        "period": period or "6mo",
        "messages": [],
        "pending_strategy": None,
        "pending_order": None,
        "last_run_id": None,
        "title_locked": False,
        "created_at": now,
        "updated_at": now,
    }


def create_new_assistant_thread(symbol: str = "", period: str = "6mo") -> dict[str, Any]:
    sid = f"chat_{uuid.uuid4().hex[:10]}"
    sess = get_or_create_assistant_thread(sid, symbol=symbol, period=period)
    sess["title"] = "New Chat"
    sess["title_locked"] = False
    persist_assistant_thread(sess)
    return sess


def rename_assistant_thread(session_id: str, title: str) -> dict[str, Any] | None:
    sess = get_assistant_thread(session_id)
    clean = (title or "").strip()[:80]
    if not sess or not clean:
        return None
    sess["title"] = clean
    sess["title_locked"] = True
    persist_assistant_thread(sess)
    return sess


def delete_assistant_thread(session_id: str) -> dict[str, Any]:
    sid = (session_id or "").strip()
    conn = _db_conn()
    try:
        with conn:
            cur = conn.execute("DELETE FROM assistant_threads WHERE session_id=?", (sid,))
            deleted = cur.rowcount > 0
    finally:
        conn.close()
    return {"status": "deleted" if deleted else "not_found", "session_id": sid, "threads": list_assistant_threads()}


def recent_executions(limit=100):
    """Collect only execution summaries. Keep chat text and memory excerpts out of aggregate results."""
    conn = _db_conn()
    try:
        rows = conn.execute("""
            SELECT json_extract(item.value, '$.execution')
            FROM assistant_threads AS thread, json_each(thread.messages_json) AS item
            WHERE json_type(item.value, '$.execution') = 'object'
            ORDER BY json_extract(item.value, '$.ts') DESC LIMIT ?
        """, (limit,)).fetchall()
        return [json.loads(r[0]) for r in rows]
    finally:
        conn.close()
