"""Live multi-agent BUY/SELL/HOLD signal evaluation over real-time market & portfolio data."""
from __future__ import annotations

import json
import math
import re
import time
from typing import Any, TypeGuard

from src.agent.protocol import _safe_get, _unpack_response
from src.core.grounding import verify_report
from src.providers.gateway import FreeTierGateway


def _is_finite_num(val: Any) -> TypeGuard[int | float]:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, val))


def _normalize_stance(raw: Any) -> str:
    s = str(raw or "").strip().lower()
    if s in ("buy", "bullish", "long"):
        return "buy"
    if s in ("sell", "bearish", "short", "reduce"):
        return "sell"
    return "hold"


def _parse_agent_json(text: str) -> dict[str, Any] | None:
    raw = (text or "").strip()
    if not raw:
        return None
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, re.DOTALL | re.IGNORECASE)
    if fenced:
        raw = fenced.group(1)
    else:
        brace = re.search(r"\{.*\}", raw, re.DOTALL)
        if brace:
            raw = brace.group(0)
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


def _call_llm_json(gateway: Any, system_prompt: str, user_prompt: str, usage: list[int]) -> tuple[dict[str, Any] | None, str]:
    if gateway is None:
        return None, "deterministic"
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]
    try:
        if hasattr(gateway, "chat"):
            raw = gateway.chat(messages, tools=None, stream=False)
        elif hasattr(gateway, "stream_chat"):
            raw = gateway.stream_chat(messages, tools=None)
        else:
            return None, "deterministic"
        resp = _unpack_response(raw)
        model = str(_safe_get(resp, "model", default="mock") or "mock")
        if model in ("mock", "deterministic"):
            return None, model
        usage.append(int(_safe_get(_safe_get(resp, "usage", default={}), "total_tokens", default=0) or 0))
        choices = _safe_get(resp, "choices", default=[]) or []
        if not choices:
            return None, model
        msg = _safe_get(choices[0], "message", default={})
        content = str(_safe_get(msg, "content", default="") or "")
        return _parse_agent_json(content), model
    except Exception:
        return None, "error"


def _build_snapshot(
    market_payload: dict[str, Any],
    daily_payload: dict[str, Any] | None,
    fundamentals: dict[str, Any] | None,
    portfolio: dict[str, Any] | None,
) -> dict[str, Any]:
    summary = market_payload.get("summary") or {}
    daily_summary = (daily_payload or {}).get("summary") or {}
    bars = market_payload.get("bars") or []
    fund = fundamentals if isinstance(fundamentals, dict) and not fundamentals.get("error") else {}
    port = portfolio if isinstance(portfolio, dict) else {}

    raw_close = summary.get("last_close")
    if not _is_finite_num(raw_close):
        raw_close = daily_summary.get("last_close")
    last_close = round(float(raw_close) if _is_finite_num(raw_close) else 0.0, 2)

    raw_day_chg = daily_summary.get("day_change_pct")
    if not _is_finite_num(raw_day_chg):
        raw_day_chg = summary.get("day_change_pct")
    day_change_pct = float(raw_day_chg) if _is_finite_num(raw_day_chg) else 0.0

    rsi14 = summary.get("latest_rsi14")
    sma20 = summary.get("latest_sma20")
    sma50 = summary.get("latest_sma50")
    interval_str = market_payload.get("interval") or "5m"
    is_intraday = interval_str.endswith(("m", "h"))

    # Use last completed bar volume if the forming candle has 0 / tiny volume
    completed_vol = int(summary.get("last_volume") or 0)
    avg_vol = int(summary.get("avg_volume") or 0)
    if completed_vol == 0 and len(bars) >= 2:
        completed_vol = int(bars[-2].get("volume") or 0)
    vol_ratio = round(completed_vol / avg_vol, 2) if avg_vol > 0 else None

    d_rsi14 = daily_summary.get("latest_rsi14")
    d_sma20 = daily_summary.get("latest_sma20")
    d_sma50 = daily_summary.get("latest_sma50")

    return {
        "symbol": market_payload.get("symbol") or "UNKNOWN",
        "period": market_payload.get("period") or "1d",
        "interval": interval_str,
        "is_intraday": is_intraday,
        "end_date": market_payload.get("end_date"),
        "source": market_payload.get("source") or "yfinance",
        "last_close": last_close,
        "day_change_pct": round(float(day_change_pct), 2),
        "period_change_pct": round(float(summary.get("period_change_pct") or 0.0), 2),
        "period_high": round(float(summary.get("period_high") or last_close), 2),
        "period_low": round(float(summary.get("period_low") or last_close), 2),
        "rsi14": round(float(rsi14), 2) if _is_finite_num(rsi14) else (round(float(d_rsi14), 2) if _is_finite_num(d_rsi14) else None),
        "sma20": round(float(sma20), 2) if _is_finite_num(sma20) else (round(float(d_sma20), 2) if _is_finite_num(d_sma20) else None),
        "sma50": round(float(sma50), 2) if _is_finite_num(sma50) else (round(float(d_sma50), 2) if _is_finite_num(d_sma50) else None),
        "chart_indicators": {
            "timeframe": f"{market_payload.get('period') or '1d'} ({interval_str})",
            "rsi14": round(float(rsi14), 2) if _is_finite_num(rsi14) else None,
            "sma20": round(float(sma20), 2) if _is_finite_num(sma20) else None,
            "sma50": round(float(sma50), 2) if _is_finite_num(sma50) else None,
            "completed_bar_volume": completed_vol,
            "avg_bar_volume": avg_vol,
            "volume_ratio_vs_avg": vol_ratio,
        },
        "daily_trend": {
            "daily_rsi14": round(float(d_rsi14), 2) if _is_finite_num(d_rsi14) else None,
            "daily_sma20": round(float(d_sma20), 2) if _is_finite_num(d_sma20) else None,
            "daily_sma50": round(float(d_sma50), 2) if _is_finite_num(d_sma50) else None,
            "daily_1mo_change_pct": round(float(daily_summary.get("period_change_pct") or 0.0), 2) if daily_summary else None,
        },
        "last_volume": completed_vol,
        "avg_volume": avg_vol,
        "recent_closes": [
            {"date": b.get("date"), "close": b.get("close"), "volume": b.get("volume")}
            for b in bars[-6:]
        ],
        "fundamentals": {
            "sector": fund.get("sector"),
            "currency": fund.get("currency"),
            "trailingPE": round(float(fund["trailingPE"]), 2) if _is_finite_num(fund.get("trailingPE")) else None,
            "forwardPE": round(float(fund["forwardPE"]), 2) if _is_finite_num(fund.get("forwardPE")) else None,
            "fiftyTwoWeekHigh": round(float(fund["fiftyTwoWeekHigh"]), 2) if _is_finite_num(fund.get("fiftyTwoWeekHigh")) else None,
            "fiftyTwoWeekLow": round(float(fund["fiftyTwoWeekLow"]), 2) if _is_finite_num(fund.get("fiftyTwoWeekLow")) else None,
            "targetMeanPrice": round(float(fund["targetMeanPrice"]), 2) if _is_finite_num(fund.get("targetMeanPrice")) else None,
        },
        "portfolio": {
            "cash": round(float(port.get("cash", 1000000.0)), 2),
            "total_nav": round(float(port.get("total_nav", 1000000.0)), 2),
            "held_qty": int(port.get("held_qty", 0) or 0),
            "held_weight_pct": round(float(port.get("held_weight_pct", 0.0)), 2),
            "open_positions": int(port.get("open_positions", 0) or 0),
            "max_additional_buy_qty": (
                0
                if (bool(port.get("halted", False)) or last_close <= 0 or (int(port.get("open_positions", 0) or 0) >= 5 and int(port.get("held_qty", 0) or 0) == 0))
                else max(0, int(min(
                    float(port.get("cash", 1000000.0)),
                    max(0.0, float(port.get("total_nav", 1000000.0)) * 0.10 - int(port.get("held_qty", 0) or 0) * last_close),
                ) // last_close))
            ),
            "halted": bool(port.get("halted", False)),
        },
    }


def _quantitative_technical(snap: dict[str, Any]) -> dict[str, Any]:
    px = float(snap["last_close"] or 0.0)
    sma20 = snap.get("sma20")
    sma50 = snap.get("sma50")
    rsi = snap.get("rsi14")
    p_chg = float(snap.get("period_change_pct") or 0.0)
    d_chg = float(snap.get("day_change_pct") or 0.0)

    score = 0.0
    reasons = []
    if px > 0 and sma20:
        if px > sma20:
            score += 25
            reasons.append(f"price {px} above SMA20 {sma20}")
        else:
            score -= 25
            reasons.append(f"price {px} below SMA20 {sma20}")
    if sma20 and sma50:
        if sma20 > sma50:
            score += 20
            reasons.append(f"SMA20 {sma20} > SMA50 {sma50}")
        else:
            score -= 20
            reasons.append(f"SMA20 {sma20} < SMA50 {sma50}")
    if rsi is not None:
        if rsi < 35:
            score += 25
            reasons.append(f"RSI(14) {rsi} oversold bounce zone")
        elif rsi > 72:
            score -= 25
            reasons.append(f"RSI(14) {rsi} overbought stretch")
        elif rsi >= 52:
            score += 12
            reasons.append(f"RSI(14) {rsi} constructive momentum")
        else:
            score -= 8
            reasons.append(f"RSI(14) {rsi} muted")
    if d_chg >= 0.75:
        score += 15
    elif d_chg <= -0.75:
        score -= 15
    if p_chg >= 2.0:
        score += 10
    elif p_chg <= -2.0:
        score -= 10

    score = int(_clamp(round(score), -100, 100))
    stance = "buy" if score >= 20 else ("sell" if score <= -20 else "hold")
    if not reasons:
        reasons.append(f"1D move {d_chg:+.2f}% at {px}")
    return {
        "role": "technical_analyst",
        "label": "Technical & Trend Agent",
        "stance": stance,
        "score": score,
        "summary": "; ".join(reasons[:3]) + ".",
        "model": "quantitative",
    }


def _quantitative_fundamental_risk(snap: dict[str, Any]) -> dict[str, Any]:
    px = float(snap["last_close"] or 0.0)
    fund = snap.get("fundamentals") or {}
    port = snap.get("portfolio") or {}
    pe = fund.get("trailingPE")
    tgt = fund.get("targetMeanPrice")
    hi52 = fund.get("fiftyTwoWeekHigh")
    lo52 = fund.get("fiftyTwoWeekLow")

    score = 0.0
    reasons = []
    if px > 0 and tgt:
        upside = ((float(tgt) - px) / px) * 100.0
        if upside >= 8.0:
            score += 30
        elif upside <= -5.0:
            score -= 30
        elif upside > 0:
            score += 10
        reasons.append(f"target {tgt} vs {px} ({upside:+.1f}%)")
    if pe is not None:
        if pe <= 22:
            score += 15
        elif pe >= 45:
            score -= 20
        reasons.append(f"trailing P/E {pe}")
    if px > 0 and hi52 and lo52 and hi52 > lo52:
        pos_52w = ((px - lo52) / (hi52 - lo52)) * 100.0
        if pos_52w <= 30:
            score += 15
        elif pos_52w >= 92:
            score -= 15
        reasons.append(f"52W range {lo52}-{hi52}")

    held_wt = float(port.get("held_weight_pct") or 0.0)
    if held_wt >= 9.5:
        score -= 15
        reasons.append(f"position weight {held_wt:.1f}% near 10% cap")
    elif port.get("halted"):
        score = min(score, -25)
        reasons.append("kill-switch halted")

    score = int(_clamp(round(score), -100, 100))
    stance = "buy" if score >= 20 else ("sell" if score <= -20 else "hold")
    if not reasons:
        reasons.append(f"cash ₹{port.get('cash', 0):,.0f}, max 10% cap")
    return {
        "role": "valuation_risk_analyst",
        "label": "Valuation & Risk Agent",
        "stance": stance,
        "score": score,
        "summary": "; ".join(reasons[:3]) + ".",
        "model": "quantitative",
    }


def _quantitative_pm(snap: dict[str, Any], tech: dict[str, Any], fund_risk: dict[str, Any]) -> dict[str, Any]:
    px = float(snap["last_close"] or 0.0)
    port = snap.get("portfolio") or {}
    held_qty = int(port.get("held_qty") or 0)
    halted = bool(port.get("halted"))

    combined = round(0.55 * float(tech["score"]) + 0.45 * float(fund_risk["score"]))
    if halted:
        verdict = "hold"
    elif combined >= 18:
        verdict = "buy"
    elif combined <= -18:
        verdict = "sell"
    else:
        verdict = "hold"

    if verdict == "sell" and held_qty == 0 and combined > -35:
        verdict = "hold"

    confidence = int(_clamp(50 + abs(combined) * 0.45, 35, 95))
    max_buy_qty = int(port.get("max_additional_buy_qty", 0) or 0)
    suggested_qty = max_buy_qty if verdict == "buy" else (held_qty if verdict == "sell" else 0)

    hi = float(snap.get("period_high") or px)
    lo = float(snap.get("period_low") or px)
    stop_loss = round(max(lo * 0.99, px * 0.97), 2) if px > 0 else 0.0
    tgt_fund = (snap.get("fundamentals") or {}).get("targetMeanPrice")
    target_price = round(float(tgt_fund), 2) if (_is_finite_num(tgt_fund) and float(tgt_fund) > px) else round(max(hi, px * 1.04), 2)

    rationale = (
        f"Technical ({tech['stance'].upper()}) and valuation/risk "
        f"({fund_risk['stance'].upper()}) yield {verdict.upper()} at {px}."
    )
    risk_note = "Monitor 15% drawdown kill-switch and 10% single-position cap."
    if halted:
        risk_note = "Trading is currently HALTED in SQLite controls."

    return {
        "verdict": verdict,
        "confidence": confidence,
        "entry_price": round(px, 2),
        "stop_loss": stop_loss,
        "target_price": target_price,
        "suggested_qty": max(0, suggested_qty),
        "weights": {"technical": .55, "valuation": .45, "combined": combined},
        "rationale": rationale,
        "risks": risk_note,
        "model": "quantitative",
    }


_UNSET = object()


def evaluate_live_signal(
    market_payload: dict[str, Any],
    daily_payload: dict[str, Any] | None = None,
    fundamentals: dict[str, Any] | None = None,
    portfolio: dict[str, Any] | None = None,
    gateway: Any = _UNSET,
) -> dict[str, Any]:
    """Run live multi-agent BUY/SELL/HOLD committee over the current market snapshot."""
    snap = _build_snapshot(market_payload, daily_payload, fundamentals, portfolio)
    if snap["last_close"] <= 0:
        return {
            "symbol": snap["symbol"],
            "verdict": "hold",
            "confidence": 0,
            "mode": "unavailable",
            "snapshot": snap,
            "agents": [],
            "pm": {"verdict": "hold", "confidence": 0, "rationale": "No live market bars available."},
            "grounding": {"verified": False, "reason": "no_artifacts", "matched": 0, "total": 0, "mismatches": []},
            "generated_at": time.time(),
        }

    if gateway is _UNSET:
        try:
            gw = FreeTierGateway(request_timeout=15.0)
            gateway = gw if any(p.api_key for p in gw.providers) else None
        except Exception:
            gateway = None

    usage: list[int] = []
    snap_json = json.dumps(snap, default=str)

    # 1. Technical & Trend Agent
    tech_fb = _quantitative_technical(snap)
    tech_parsed, tech_model = _call_llm_json(
        gateway,
        (
            "You are the Technical & Trend Analyst ONLY. Analyze ONLY price momentum, chart_indicators "
            "(intraday interval RSI/SMA20/volume ratio), daily_trend (daily_rsi14, daily_sma20), and support/resistance "
            "(period_low/period_high). Do NOT discuss P/E, valuation targets, or portfolio sizing. "
            "Never call an intraday 5m SMA a 20-day SMA. Reply strictly as JSON: "
            '{"stance":"buy"|"sell"|"hold","score":<int -100..100>,"summary":"<1 concise technical sentence citing RSI, SMA20, or levels>"}'
        ),
        f"LIVE SNAPSHOT:\n{snap_json}",
        usage,
    )
    if tech_parsed and "stance" in tech_parsed:
        tech_agent = {
            "role": "technical_analyst",
            "label": "Technical & Trend Agent",
            "stance": _normalize_stance(tech_parsed.get("stance")),
            "score": int(_clamp(float(tech_parsed.get("score", tech_fb["score"]) or 0), -100, 100)),
            "summary": str(tech_parsed.get("summary") or tech_fb["summary"])[:320],
            "model": tech_model,
        }
    else:
        tech_agent = tech_fb

    # 2. Valuation & Risk Agent
    fund_fb = _quantitative_fundamental_risk(snap)
    fund_parsed, fund_model = _call_llm_json(
        gateway,
        (
            "You are the Valuation & Portfolio Risk Analyst ONLY (10% max position, 5 max positions, 15% max drawdown). "
            "Analyze ONLY trailingPE, forwardPE, targetMeanPrice upside %, 52W range, and portfolio.held_weight_pct / max_additional_buy_qty. "
            "Do NOT repeat RSI or intraday SMA numbers. Reply strictly as JSON: "
            '{"stance":"buy"|"sell"|"hold","score":<int -100..100>,"summary":"<1 concise valuation/risk sentence citing P/E, target, or cap>"}'
        ),
        f"LIVE SNAPSHOT:\n{snap_json}",
        usage,
    )
    if fund_parsed and "stance" in fund_parsed:
        fund_agent = {
            "role": "valuation_risk_analyst",
            "label": "Valuation & Risk Agent",
            "stance": _normalize_stance(fund_parsed.get("stance")),
            "score": int(_clamp(float(fund_parsed.get("score", fund_fb["score"]) or 0), -100, 100)),
            "summary": str(fund_parsed.get("summary") or fund_fb["summary"])[:320],
            "model": fund_model,
        }
    else:
        fund_agent = fund_fb

    # 3. Live PM Signal Synthesizer
    pm_fb = _quantitative_pm(snap, tech_agent, fund_agent)
    pm_parsed, pm_model = _call_llm_json(
        gateway,
        (
            "You are the Live Portfolio Manager synthesizing the Technical and Valuation/Risk agents into an actionable BUY, SELL, or HOLD trade call. "
            "Explain the trade-off and entry/exit trigger without copying the analyst sentences verbatim. "
            "Use ONLY exact numbers from the snapshot (INR) and respect portfolio.max_additional_buy_qty for BUY and portfolio.held_qty for SELL. Reply strictly as JSON: "
            '{"verdict":"buy"|"sell"|"hold","confidence":<int 0..100>,"stop_loss":<number>,"target_price":<number>,'
            '"suggested_qty":<int>=0,"rationale":"<1-2 concise sentences on decision & trigger>","risks":"<1 concise invalidation trigger>"}'
        ),
        (
            f"LIVE SNAPSHOT:\n{snap_json}\n\n"
            f"TECHNICAL AGENT: {json.dumps(tech_agent)}\n"
            f"VALUATION & RISK AGENT: {json.dumps(fund_agent)}"
        ),
        usage,
    )

    if pm_parsed and "verdict" in pm_parsed:
        verdict = _normalize_stance(pm_parsed.get("verdict"))
        if snap["portfolio"]["halted"]:
            verdict = "hold"
        stop_loss = float(pm_parsed["stop_loss"]) if _is_finite_num(pm_parsed.get("stop_loss")) else pm_fb["stop_loss"]
        target_px = float(pm_parsed["target_price"]) if _is_finite_num(pm_parsed.get("target_price")) else pm_fb["target_price"]
        raw_qty = int(pm_parsed["suggested_qty"]) if _is_finite_num(pm_parsed.get("suggested_qty")) else pm_fb["suggested_qty"]
        if verdict == "buy":
            sugg_qty = min(max(0, raw_qty), int(snap["portfolio"].get("max_additional_buy_qty", 0) or 0))
        elif verdict == "sell":
            sugg_qty = min(max(0, raw_qty), int(snap["portfolio"].get("held_qty", 0) or 0))
        else:
            sugg_qty = 0
        pm_agent = {
            "role": "pm_signal",
            "label": "PM Signal Synthesizer",
            "stance": verdict,
            "verdict": verdict,
            "confidence": int(_clamp(float(pm_parsed.get("confidence", pm_fb["confidence"]) or 50), 0, 100)),
            "entry_price": snap["last_close"],
            "stop_loss": round(stop_loss, 2),
            "target_price": round(target_px, 2),
            "suggested_qty": max(0, sugg_qty),
            "rationale": str(pm_parsed.get("rationale") or pm_fb["rationale"])[:420],
            "risks": str(pm_parsed.get("risks") or pm_fb["risks"])[:240],
            "model": pm_model,
        }
    else:
        pm_agent = {
            "role": "pm_signal",
            "label": "PM Signal Synthesizer",
            "stance": pm_fb["verdict"],
            **pm_fb,
        }

    agents = [tech_agent, fund_agent, {
        "role": "pm_signal",
        "label": "PM Signal Synthesizer",
        "stance": pm_agent["verdict"],
        "score": pm_agent["confidence"],
        "summary": pm_agent["rationale"],
        "model": pm_agent["model"],
    }]

    used_live_llm = any(a.get("model") not in (None, "", "quantitative", "mock", "deterministic", "error") for a in agents)
    primary_model = next((a["model"] for a in reversed(agents) if a.get("model") not in (None, "", "quantitative", "error")), "quantitative")

    # Grounding verification against exact live snapshot numbers
    ground_metrics = {
        "last_close": snap["last_close"],
        "day_change_pct": snap["day_change_pct"],
        "period_change_pct": snap["period_change_pct"],
        "period_high": snap["period_high"],
        "period_low": snap["period_low"],
        "rsi14": snap["rsi14"],
        "sma20": snap["sma20"],
        "sma50": snap["sma50"],
        "max_pos_pct": 10.0,
        "max_dd_pct": 15.0,
        "max_cap_inr": 100000.0,
        "fundamentals": snap["fundamentals"],
        "portfolio": snap["portfolio"],
        "daily_trend": snap["daily_trend"],
        "chart_indicators": snap["chart_indicators"],
    }
    report_txt = " ".join([
        str(tech_agent.get("summary") or ""),
        str(fund_agent.get("summary") or ""),
        str(pm_agent.get("rationale") or ""),
        str(pm_agent.get("risks") or ""),
    ])
    grounding = verify_report(report_txt, {"metrics": ground_metrics, "audit_log": []})
    if used_live_llm and not grounding["verified"]:
        pm_agent.update(verdict="hold", stance="hold", suggested_qty=0, confidence=0,
                        rationale="Research withheld because numeric evidence is incomplete.")
        agents[-1].update(stance="hold", score=0, summary=pm_agent["rationale"])

    return {
        "symbol": snap["symbol"],
        "period": snap["period"],
        "interval": snap["interval"],
        "verdict": pm_agent["verdict"],
        "confidence": pm_agent["confidence"],
        "mode": "live_ai" if used_live_llm else "quantitative_fallback",
        "model": primary_model,
        "tokens": sum(usage),
        "snapshot": snap,
        "agents": agents,
        "pm": pm_agent,
        "grounding": grounding,
        "generated_at": time.time(),
    }
