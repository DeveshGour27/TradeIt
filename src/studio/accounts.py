"""Personal Studio workspaces. The legacy local workstation has no remote account access."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field, SecretStr, field_validator

router = APIRouter()
COOKIE = "tradeit_session"
TTL = 12 * 3600
DEFAULT = {"symbols": ["RELIANCE.NS", "TCS.NS", "INFY.NS"], "alerts": []}


@contextmanager
def database():
    url = os.getenv("STUDIO_DATABASE_URL")
    if url:
        import psycopg

        db = psycopg.connect(url)
    else:
        Path("data").mkdir(exist_ok=True)
        db = sqlite3.connect("data/studio.db", timeout=10)
    try:

        def run(sql, params=()):
            return db.execute(sql.replace("?", "%s") if url else sql, params)

        run("""CREATE TABLE IF NOT EXISTS studio_accounts (
             id TEXT PRIMARY KEY, username TEXT UNIQUE NOT NULL, salt TEXT NOT NULL,
             digest TEXT NOT NULL, prefs TEXT NOT NULL)""")
        run("""CREATE TABLE IF NOT EXISTS studio_sessions (
             token TEXT PRIMARY KEY, owner TEXT REFERENCES studio_accounts(id), expires BIGINT NOT NULL)""")
        yield run
        db.commit()
    finally:
        db.close()


def hashed(token):
    return hashlib.sha256(token.encode()).hexdigest()


def lookup(token):
    if not token:
        return None
    with database() as run:
        row = run(
            """SELECT a.id, a.username, a.prefs FROM studio_accounts a JOIN studio_sessions s
                     ON a.id=s.owner WHERE token=? AND expires>?""",
            (hashed(token), int(time.time())),
        ).fetchone()
        if row:
            return dict(id=row[0], name=row[1], prefs=json.loads(row[2]))
    return None


def account(request: Request):
    return lookup(request.cookies.get(COOKIE))


def require(request: Request):
    user = account(request)
    if not user:
        raise HTTPException(401, "Sign in to use a personal workspace.")
    return user


def ledger(owner: str) -> Path:
    return Path("data/studio") / owner / "paper.db"


class Credentials(BaseModel):
    username: str = Field(pattern=r"^[a-zA-Z0-9_-]{3,32}$")
    password: SecretStr = Field(min_length=10, max_length=128)


@router.get("/session")
def session(request: Request):
    user = account(request)
    return dict(
        name=user["name"] if user else None, prefs=user["prefs"] if user else DEFAULT, hosted=request.app.state.hosted
    )


@router.post("/session/{action}")
def login(action: str, body: Credentials, response: Response):
    if action not in ("register", "login"):
        raise HTTPException(404)
    name = body.username.lower()
    with database() as run:
        row = run("SELECT id,salt,digest FROM studio_accounts WHERE username=?", (name,)).fetchone()
        salt = row[1] if row else secrets.token_hex(16)
        digest = hashlib.scrypt(
            body.password.get_secret_value().encode(), salt=bytes.fromhex(salt), n=2**15, r=8, p=2, maxmem=64 * 1024**2
        ).hex()
        if action == "register":
            owner = secrets.token_hex(16)
            created = run(
                """INSERT INTO studio_accounts VALUES (?,?,?,?,?)
                             ON CONFLICT(username) DO NOTHING""",
                (owner, name, salt, digest, json.dumps(DEFAULT)),
            )
            if not created.rowcount:
                raise HTTPException(409, "Choose a different username.")
        elif not row or not hmac.compare_digest(row[2], digest):
            raise HTTPException(401, "Username or password incorrect.")
        else:
            owner = row[0]
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        run("DELETE FROM studio_sessions WHERE expires<=?", (now,))
        run("INSERT INTO studio_sessions VALUES (?,?,?)", (hashed(token), owner, now + TTL))
    response.set_cookie(
        COOKIE,
        token,
        max_age=TTL,
        httponly=True,
        secure=os.getenv("STUDIO_HTTPS") == "1",
        samesite="strict",
        path="/api/studio",
    )
    return {"name": name}


@router.delete("/session")
def logout(request: Request, response: Response):
    with database() as run:
        run("DELETE FROM studio_sessions WHERE token=?", (hashed(request.cookies.get(COOKIE, "")),))
    response.delete_cookie(COOKIE, path="/api/studio")
    return {"ok": True}


class Alert(BaseModel):
    symbol: str = Field(pattern=r"^[A-Z0-9&-]{1,24}\.(NS|BO)$")
    above: bool
    price: float = Field(gt=0, le=1e8)


class Preferences(BaseModel):
    symbols: list[str] = Field(min_length=1, max_length=8)
    alerts: list[Alert] = Field(max_length=16)

    @field_validator("symbols")
    @classmethod
    def validate_symbols(cls, symbols):
        from src.studio.feeds import ticker

        return list(dict.fromkeys(ticker(s) for s in symbols))


@router.put("/preferences")
def save_preferences(request: Request, data: Preferences):
    owner = require(request)["id"]
    with database() as run:
        run("UPDATE studio_accounts SET prefs=? WHERE id=?", (data.model_dump_json(), owner))
    return data
