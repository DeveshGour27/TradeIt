"""Restricted hosted entry point. No local chat, filesystem, reset or agent tools."""

from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from src.studio.api import UI, install

app = FastAPI(title="TradeIt Studio")
install(app, hosted=True)
app.mount("/static", StaticFiles(directory=str(UI)), name="static")


@app.get("/")
def home():
    return RedirectResponse("/studio")


@app.get("/health")
def health():
    return {"status": "ok"}
