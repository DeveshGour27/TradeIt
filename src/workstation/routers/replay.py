"""Replay API. Clients submit decisions only, never prices, holdings or a future cursor."""

from datetime import date
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from src.workstation import replay

router = APIRouter(prefix="/replay")


class Start(BaseModel):
    symbol: str = Field(default="RELIANCE.NS", pattern=r"^[a-zA-Z0-9&-]{1,25}(\.[nN][sS]|\.[bB][oO])?$")
    start: date
    sessions: Literal[20, 60, 120] = 60
    source: Literal["history", "cached", "demo"] = "history"


class Decision(BaseModel):
    version: int = Field(ge=0, strict=True)
    action: Literal["buy", "sell", "hold"]
    qty: int = Field(default=0, ge=0, le=10000000, strict=True)
    steps: int = Field(default=1, ge=1, le=120, strict=True)
    note: str = Field(default="", max_length=240)


@router.post("")
def start(req: Start):
    try:
        return replay.create(*replay.load_prices(req.symbol, req.start, req.sessions, req.source))
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/{key}")
def current(key: str):
    try:
        return replay.view(replay.read(key))
    except KeyError as exc:
        raise HTTPException(404, "Replay not found.") from exc


@router.post("/{key}/step")
def step(key: str, req: Decision):
    try:
        return replay.step(key, req)
    except KeyError as exc:
        raise HTTPException(404, "Replay not found.") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/{key}/restart")
def restart(key: str):
    try:
        previous = replay.read(key)
    except KeyError as exc:
        raise HTTPException(404, "Replay not found.") from exc
    return replay.create(previous["symbol"], previous["source"], previous["bars"])
