"""SQLite session/strategy store."""
import json
import sqlite3
from pathlib import Path

DB_PATH = Path("data/vibe.db")

class SQLiteStore:
    def __init__(self, db_path=DB_PATH):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(db_path))
        self.conn.row_factory = sqlite3.Row
        self._init()

    def _init(self):
        c = self.conn
        c.execute("""CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, title TEXT, created TEXT, updated TEXT)""")
        c.execute("""CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, role TEXT, content TEXT, ts TEXT)""")
        c.execute("""CREATE TABLE IF NOT EXISTS strategies (id TEXT PRIMARY KEY, name TEXT, code TEXT, metrics TEXT, created TEXT)""")
        c.commit()

    def create_session(self, sid, title=""):
        self.conn.execute("INSERT OR REPLACE INTO sessions (id,title,created,updated) VALUES (?,?,?,?)",
                          (sid, title, self._now(), self._now()))
        self.conn.commit()

    def add_message(self, sid, role, content):
        self.conn.execute("INSERT INTO messages (session_id,role,content,ts) VALUES (?,?,?,?)",
                          (sid, role, content, self._now()))
        self.conn.execute("UPDATE sessions SET updated=? WHERE id=?", (self._now(), sid))
        self.conn.commit()

    def clear_messages(self, sid):
        with self.conn:
            self.conn.execute("DELETE FROM messages WHERE session_id=?", (sid,))

    def get_messages(self, sid):
        rows = self.conn.execute("SELECT role,content FROM messages WHERE session_id=? ORDER BY id", (sid,)).fetchall()
        return [{"role": r["role"], "content": r["content"]} for r in rows]

    def save_strategy(self, sid, name, code, metrics=None):
        self.conn.execute("INSERT OR REPLACE INTO strategies (id,name,code,metrics,created) VALUES (?,?,?,?,?)",
                          (sid, name, code, json.dumps(metrics or {}), self._now()))
        self.conn.commit()

    def _now(self):
        from datetime import datetime
        return datetime.now().isoformat()
