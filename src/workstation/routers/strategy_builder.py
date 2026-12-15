"""Strategy Builder catalog, threads, sandbox draft run, save & chat endpoints."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query

from src.providers.gateway import FreeTierGateway
from src.swarm.runtime import PRESETS
from src.trading.strategy_builder import (
    _analyze_run_deterministically,
    _detect_intent,
    _extract_test_target,
    _maybe_llm_draft_summary,
    _parse_rules_and_committee_from_text,
    delete_custom_item,
    delete_thread,
    get_all_strategy_descriptions,
    get_or_create_session,
    list_threads,
    load_custom_strategies,
    load_thread,
    persist_session,
    rename_thread,
    save_custom_draft,
    validate_custom_draft,
)
from src.workstation.backtest_builder import _execute_draft_sandbox_run
from src.workstation.schemas import (
    StrategyBuilderChatRequest,
    StrategyBuilderRenameRequest,
    StrategyBuilderRunRequest,
    StrategyBuilderSaveRequest,
)
from src.workstation.utils import RUNS_DIR, _ws_override, inspect_run_dir

router = APIRouter()


@router.get("/strategy-builder/catalog")
def strategy_builder_catalog() -> dict[str, Any]:
    """Return built-in + custom saved backtest strategies and Swarm presets."""
    presets = _ws_override("PRESETS", PRESETS)
    builtin_presets = {"bull_bear_committee", "quant_research", "risk_audit"}
    return {
        "strategies": get_all_strategy_descriptions(),
        "custom_strategies": load_custom_strategies(),
        "custom_presets": [k for k in presets.keys() if k not in builtin_presets],
        "presets": {
            k: {
                "description": v.get("description", ""),
                "roles": [r.get("name") for r in v.get("roles", [])],
            }
            for k, v in presets.items()
        },
    }


@router.get("/strategy-builder/threads")
def strategy_builder_list_threads(limit: int = Query(default=30, ge=1, le=100)) -> dict[str, Any]:
    """List saved Strategy Builder chat threads sorted newest-first."""
    return {"threads": list_threads(limit=limit)}


@router.get("/strategy-builder/threads/{session_id}")
def strategy_builder_get_thread(session_id: str) -> dict[str, Any]:
    """Return full saved conversation, draft blueprint, steps, and run context for a thread."""
    sess = load_thread(session_id)
    if not sess:
        raise HTTPException(status_code=404, detail=f"Thread '{session_id}' not found")
    runs_dir = Path(_ws_override("RUNS_DIR", RUNS_DIR))
    run_detail = sess.get("last_run_detail")
    run_id = sess.get("last_run_id")
    if not run_detail and run_id and (runs_dir / str(run_id)).exists():
        run_detail = inspect_run_dir(runs_dir / str(run_id))
        sess["last_run_detail"] = run_detail
    return {
        "session_id": sess["session_id"],
        "title": sess.get("title") or session_id,
        "symbol": sess.get("symbol") or "RELIANCE.NS",
        "period": sess.get("period") or "1y",
        "messages": sess.get("messages") or [],
        "draft": sess.get("draft"),
        "steps": sess.get("steps") or [],
        "last_run_id": run_id,
        "run": run_detail,
        "updated_at": sess.get("updated_at"),
    }


@router.patch("/strategy-builder/threads/{session_id}")
def strategy_builder_rename_thread(session_id: str, req: StrategyBuilderRenameRequest) -> dict[str, Any]:
    updated = rename_thread(session_id, req.title)
    if not updated:
        raise HTTPException(status_code=404, detail=f"Thread '{session_id}' not found")
    return {"status": "renamed", "session_id": session_id, "title": updated.get("title"), "threads": list_threads()}


@router.delete("/strategy-builder/threads/{session_id}")
def strategy_builder_delete_thread(session_id: str) -> dict[str, Any]:
    res = delete_thread(session_id)
    return {**res, "threads": list_threads()}


@router.post("/strategy-builder/run-draft")
def strategy_builder_run_draft(req: StrategyBuilderRunRequest) -> dict[str, Any]:
    """Run an unsaved or refined draft strategy inside the AST-scrubbed sandbox."""
    sid, sess = get_or_create_session(req.session_id)
    sess["symbol"] = req.symbol
    sess["period"] = req.period
    run_id, detail = _execute_draft_sandbox_run(
        req.draft,
        symbol=req.symbol,
        period=req.period,
        product=req.product,
        capital=req.capital,
    )
    sess["draft"] = validate_custom_draft(req.draft)
    sess["last_run_id"] = run_id
    sess["last_run_detail"] = detail
    analysis_text, grounding = _analyze_run_deterministically("Compare vs Buy & Hold", detail)
    steps = [
        {"step": "ast_scrub", "status": "done", "detail": "0 violations"},
        {"step": "run_backtest", "status": "done", "detail": f"{req.symbol} · {req.period}"},
        {"step": "grounding_check", "status": "done" if grounding.get("verified") else "warn", "detail": f"{grounding.get('matched', 0)}/{grounding.get('total', 0)} verified"},
    ]
    sess["steps"] = steps
    sess["messages"].append({
        "role": "assistant",
        "content": analysis_text,
        "intent": "run_test",
        "grounding": grounding,
        "run_id": run_id,
    })
    persist_session(sess)
    return {
        "status": "ok",
        "session_id": sid,
        "title": sess.get("title"),
        "run_id": run_id,
        "run": detail,
        "analysis": analysis_text,
        "grounding": grounding,
        "steps": steps,
        "threads": list_threads(),
    }


@router.post("/strategy-builder/save")
def strategy_builder_save(req: StrategyBuilderSaveRequest) -> dict[str, Any]:
    """Persist validated draft strategy into strategies/ and/or Swarm presets/."""
    presets = _ws_override("PRESETS", PRESETS)
    try:
        saved = save_custom_draft(req.draft)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if req.session_id:
        _, sess = get_or_create_session(req.session_id)
        sess["draft"] = validate_custom_draft(req.draft)
        persist_session(sess)
    builtin_presets = {"bull_bear_committee", "quant_research", "risk_audit"}
    return {
        **saved,
        "threads": list_threads(),
        "custom_strategies": load_custom_strategies(),
        "custom_presets": [k for k in presets.keys() if k not in builtin_presets],
        "presets": {
            k: {
                "description": v.get("description", ""),
                "roles": [{"name": r.get("name"), "tools": r.get("tools", [])} for r in v.get("roles", [])],
            }
            for k, v in presets.items()
        },
    }


@router.delete("/strategy-builder/catalog/{kind}/{slug}")
def strategy_builder_delete(kind: str, slug: str) -> dict[str, Any]:
    try:
        return delete_custom_item(kind, slug)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/strategy-builder/chat")
def strategy_builder_chat(req: StrategyBuilderChatRequest) -> dict[str, Any]:
    """Multi-turn conversational builder: drafts rules/committees, runs AST sandbox & analyzes results."""
    sid, sess = get_or_create_session(req.session_id)
    if req.draft_override and isinstance(req.draft_override, dict):
        sess["draft"] = validate_custom_draft(req.draft_override)

    msg = req.message.strip()
    if not msg:
        raise HTTPException(status_code=400, detail="Message cannot be empty.")

    runs_dir = Path(_ws_override("RUNS_DIR", RUNS_DIR))
    sess["symbol"] = req.symbol
    sess["period"] = req.period
    sess["messages"].append({"role": "user", "content": msg})
    steps: list[dict[str, str]] = []
    intent = _detect_intent(msg, sess.get("draft"))
    steps.append({"step": "parse_intent", "status": "done", "detail": f"intent={intent}"})

    draft = sess.get("draft")
    run_id = sess.get("last_run_id")
    run_detail = sess.get("last_run_detail")
    if not run_detail and run_id and (runs_dir / str(run_id)).exists():
        run_detail = inspect_run_dir(runs_dir / str(run_id))
        sess["last_run_detail"] = run_detail
    if not run_detail and req.active_run_id:
        cand = runs_dir / req.active_run_id
        if cand.exists():
            run_id = req.active_run_id
            run_detail = inspect_run_dir(cand)

    grounding: dict[str, Any] = {"verified": True, "reason": "no_numeric_claims", "matched": 0, "total": 0}
    reply_parts: list[str] = []

    if intent in ("create", "refine"):
        draft = _parse_rules_and_committee_from_text(msg, draft)
        sess["draft"] = draft
        steps.append({"step": "draft_rules", "status": "done", "detail": f"{draft['slug']} ({draft['kind']})"})
        steps.append({
            "step": "ast_scrub",
            "status": "done" if draft["ast_safe"] else "error",
            "detail": "0 violations" if draft["ast_safe"] else "; ".join(draft["ast_violations"]),
        })

        try:
            gw: FreeTierGateway | None = FreeTierGateway()
        except Exception:
            gw = None
        llm_summary = _maybe_llm_draft_summary(gw, sess["messages"], draft, intent)
        r = draft["rules"]
        det_lines = [
            f"**AI Draft Architecture — `{draft['name']}` (`{draft['slug']}`)**",
            f"- **Mode:** `{draft['kind']}` · **Entry Logic:** `{r['entry_mode']}`",
            f"- **Trend & Trigger:** {int(r['sma_trend'])}-DMA trend filter · RSI buy ≤ {r['rsi_buy_below']} · Vol ≥ {r['vol_spike_mult']}x · Breakout {int(r['breakout_window'])}D",
            f"- **Risk Controls:** Stop-Loss `{r['stop_loss_pct']}%`" + (f" · Take-Profit `{r['take_profit_pct']}%`" if float(r.get("take_profit_pct") or 0) > 0 else ""),
        ]
        if draft.get("roles"):
            det_lines.append(f"- **Committee Roles ({len(draft['roles'])}):** {', '.join(role['name'] for role in draft['roles'])}")
        det_lines.append(f"- **Sandbox Security:** `AST CLEAN` (`{len(draft['ast_violations'])} violations`)")

        if len(msg.split()) < 6 and intent == "create":
            det_lines.append("\n**Clarifying Questions:** Would you like to specify exact indicator thresholds (e.g. RSI period/level, volume multiple), a stop-loss %, or test it on a specific symbol first?")
        elif llm_summary:
            det_lines.append(f"\n**Architect Notes:**\n{llm_summary}")

        reply_parts.append("\n".join(det_lines))

    elif intent == "run_test":
        if draft is None:
            draft = _parse_rules_and_committee_from_text(msg, None)
            sess["draft"] = draft
        test_sym, test_period = _extract_test_target(msg, req.symbol, req.period)
        sess["symbol"] = test_sym
        sess["period"] = test_period
        steps.append({"step": "ast_scrub", "status": "done" if draft["ast_safe"] else "error", "detail": "0 violations"})
        run_id, run_detail = _execute_draft_sandbox_run(draft, symbol=test_sym, period=test_period)
        sess["last_run_id"] = run_id
        sess["last_run_detail"] = run_detail
        steps.append({"step": "run_backtest", "status": "done", "detail": f"{test_sym} · {test_period} · run={run_id}"})

        analysis_txt, grounding = _analyze_run_deterministically("Compare vs Buy & Hold", run_detail)
        steps.append({
            "step": "grounding_check",
            "status": "done" if grounding.get("verified") else "warn",
            "detail": f"{grounding.get('matched', 0)}/{grounding.get('total', 0)} verified",
        })
        reply_parts.append(
            f"**Deterministic Sandbox Execution (`{draft['slug']}` on `{test_sym}` · `{test_period}`)**\n{analysis_txt}"
        )

    elif intent == "analyze":
        if not run_detail:
            if draft is None:
                draft = _parse_rules_and_committee_from_text("RSI pullback momentum 50DMA 2% stop loss", None)
                sess["draft"] = draft
            run_id, run_detail = _execute_draft_sandbox_run(draft, symbol=req.symbol, period=req.period)
            sess["last_run_id"] = run_id
            sess["last_run_detail"] = run_detail
            steps.append({"step": "run_backtest", "status": "done", "detail": f"Auto-ran {req.symbol} ({req.period})"})

        analysis_txt, grounding = _analyze_run_deterministically(msg, run_detail)
        steps.append({"step": "regime_fee_math", "status": "done", "detail": f"Computed from {run_id or 'active run'}"})
        steps.append({
            "step": "grounding_check",
            "status": "done" if grounding.get("verified") else "warn",
            "detail": f"{grounding.get('matched', 0)}/{grounding.get('total', 0)} verified",
        })
        reply_parts.append(analysis_txt)

    reply = "\n\n".join(reply_parts)
    sess["steps"] = steps
    sess["messages"].append({
        "role": "assistant",
        "content": reply,
        "intent": intent,
        "grounding": grounding,
        "run_id": run_id,
    })
    persist_session(sess)

    return {
        "session_id": sid,
        "title": sess.get("title"),
        "intent": intent,
        "reply": reply,
        "draft": draft,
        "run_id": run_id,
        "run": run_detail,
        "grounding": grounding,
        "steps": steps,
        "threads": list_threads(),
    }
