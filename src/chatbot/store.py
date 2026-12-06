"""SQLite persistence, auto-titling & empty-thread cleanup for chatbot sessions."""
from __future__ import annotations

import json
import sqlite3
import sys
import time
import uuid
from pathlib import Path
from typing import Any

from src.trading.ticker import normalize as normalize_ticker

ASSISTANT_DB_PATH = Path("data/assistant_chats.db")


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
            created_at REAL,
            updated_at REAL
        )"""
    )
    conn.commit()
    return conn


def _derive_title(sess: dict[str, Any]) -> str:
    pending = sess.get("pending_strategy")
    if isinstance(pending, dict) and pending.get("name"):
        return f"{pending['name']}"[:48]
    for m in sess.get("messages") or []:
        if isinstance(m, dict) and m.get("role") == "user":
            txt = str(m.get("content") or "").strip()
            if txt:
                return (txt[:44] + "…") if len(txt) > 44 else txt
    return f"Chat {str(sess.get('session_id') or '')[:8]}"


def _row_to_thread(row: sqlite3.Row) -> dict[str, Any]:
    def _loads(raw: Any, fallback: Any) -> Any:
        try:
            return json.loads(raw) if raw else fallback
        except Exception:
            return fallback

    return {
        "session_id": str(row["session_id"]),
        "title": str(row["title"] or ""),
        "symbol": str(row["symbol"] or ""),
        "period": str(row["period"] or "6mo"),
        "messages": _loads(row["messages_json"], []),
        "pending_strategy": _loads(row["pending_strategy_json"], None),
        "pending_order": _loads(row["pending_order_json"], None),
        "last_run_id": row["last_run_id"],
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
    if not sess.get("title") or str(sess.get("title", "")).startswith("Chat "):
        sess["title"] = _derive_title(sess)
    conn = _db_conn()
    try:
        with conn:
            conn.execute(
                """INSERT OR REPLACE INTO assistant_threads
                   (session_id, title, symbol, period, messages_json, pending_strategy_json, pending_order_json, last_run_id, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    sid,
                    str(sess.get("title") or sid),
                    str(sess.get("symbol") or ""),
                    str(sess.get("period") or "6mo"),
                    json.dumps(sess.get("messages") or [], default=str),
                    json.dumps(sess.get("pending_strategy"), default=str) if sess.get("pending_strategy") else None,
                    json.dumps(sess.get("pending_order"), default=str) if sess.get("pending_order") else None,
                    sess.get("last_run_id"),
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
            "title": sess["title"] or _derive_title(sess),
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
        "title": "",
        "symbol": norm_sym,
        "period": period or "6mo",
        "messages": [],
        "pending_strategy": None,
        "pending_order": None,
        "last_run_id": None,
        "created_at": now,
        "updated_at": now,
    }


def create_new_assistant_thread(symbol: str = "", period: str = "6mo") -> dict[str, Any]:
    sid = f"chat_{uuid.uuid4().hex[:10]}"
    sess = get_or_create_assistant_thread(sid, symbol=symbol, period=period)
    sess["title"] = "New Chat"
    persist_assistant_thread(sess)
    return sess


def rename_assistant_thread(session_id: str, title: str) -> dict[str, Any] | None:
    sess = get_assistant_thread(session_id)
    clean = (title or "").strip()[:80]
    if not sess or not clean:
        return None
    sess["title"] = clean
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
