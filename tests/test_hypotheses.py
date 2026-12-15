import pytest
from fastapi.testclient import TestClient

from src.chatbot.hypotheses import evaluate, parse_question
from src.main import app
from src.trading.indian_fees import compute_fees
from src.trading.paper_engine import PaperEngine
from src.workstation import market_service

POSITIONS = [
    dict(symbol="TCS.NS", qty=10, avg_price=90, product="DELIVERY"),
    dict(symbol="INFY.NS", qty=20, avg_price=140, product="DELIVERY"),
]
PRICES = {"TCS.NS": 100, "INFY.NS": 150}


def model(question):
    return evaluate(parse_question(question), 6000, POSITIONS, PRICES)


def test_shocks_leave_cash_unchanged():
    shock = model("What if all my holdings fall 10%?")
    assert shock["cash"] == shock["after_cash"] == 6000
    assert shock["before"] == 10000 and shock["after"] == 9600 and shock["pct"] == -4
    assert model("What if my largest holding drops 15%?")["delta"] == -450
    assert model("TCS -5% and INFY +3%")["delta"] == 40
    assert model("What if INFY.NS rises by 10%?")["after"] == 10300
    assert model("What if TCS falls 100%?")["rows"][-1]["after_weight"] == 0
    assert POSITIONS[0]["qty"] == 10


@pytest.mark.parametrize(
    "question",
    [
        "TCS 5%",
        "TCS -101%",
        "TCS -10% and TCS.NS -7%",
        "TCS rises -5%",
        "sell 30 INFY",
        "buy 100 TCS",
        "What if XYZ drops 20%?",
    ],
)
def test_reject_ambiguous_or_impossible_scenarios(question):
    with pytest.raises(ValueError):
        model(question)


def test_trades_include_costs_and_cash_only_accounts():
    sale = model("What if I sold 10 shares of TCS?")
    fees = compute_fees(10, 100, "SELL").total
    assert sale["after_cash"] == 7000 - fees and sale["delta"] == -fees
    purchase = evaluate(parse_question("What if I buy 5 TCS shares?"), 1000, [], PRICES)
    assert purchase["after_cash"] == 500 - purchase["fees"] and purchase["delta"] == -purchase["fees"]
    assert evaluate(parse_question("market down 5%"), 500, [], {})["after"] == 500
    assert evaluate(parse_question("market down 5%"), 500, POSITIONS, {})["rows"][0]["fallback"]
    with pytest.raises(ValueError, match="reference price"):
        evaluate(parse_question("buy 10 TCS"), 500, [], {})


def test_questions_persist_without_paper_account_writes(monkeypatch):
    engine = PaperEngine()
    with engine.conn:
        engine.conn.execute("INSERT INTO positions VALUES ('TCS.NS',10,90,'DELIVERY')")
    monkeypatch.setattr(market_service, "_latest_cached_prices", lambda symbols: PRICES)
    before = list(engine.conn.iterdump())
    client = TestClient(app)
    response = client.post("/api/chat/send", json={"message": "What if I buy 5 shares of TCS?"}).json()
    assert response["hypothesis"]["rows"][0]["after_qty"] == 15 and not response.get("pending_order")
    sid = response["session_id"]
    next_turn = client.post(
        "/api/chat/send", json={"message": "TCS -5%", "portfolio_mode": True, "session_id": sid}
    ).json()
    assert next_turn["hypothesis"]["delta"] == -50
    assert client.get("/api/chat/threads/" + sid).json()["messages"][-1]["hypothesis"] == next_turn["hypothesis"]
    assert (
        client.post("/api/chat/send", json={"message": "buy 10 TCS at 100", "portfolio_mode": True}).status_code == 400
    )
    assert before == list(engine.conn.iterdump())
    engine.conn.close()


def test_previews_do_not_create_or_migrate_accounts():
    from src.trading.paper_engine import DB_PATH, read_portfolio_snapshot

    assert read_portfolio_snapshot() == (1000000, [])
    assert not DB_PATH.exists()
    engine = PaperEngine()
    with engine.conn:
        engine.conn.execute("INSERT INTO positions VALUES ('HDFC.NS',10,90,'DELIVERY')")
    before = list(engine.conn.iterdump())
    assert read_portfolio_snapshot()[1][0]["symbol"] == "HDFC.NS"
    assert list(engine.conn.iterdump()) == before
    engine.conn.close()
    assert model("What happens to my portfolio if all stocks go down 5%?")["delta"] == -200
