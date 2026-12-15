"""Fail-closed grounding: verify agent-reported NAV/P&L/fees against audit_log.json.

Pre-trade risk checks (position limits, drawdown kill switch) MUST live in
paper_engine.py and execute BEFORE an order is written to SQLite.  This file
only verifies the agent's final report against saved artifacts.
"""
import json
import re
from pathlib import Path


def load_artifacts(run_dir: Path) -> dict:
    """Load all numeric artifacts from a run directory."""
    artifacts = {}
    art = run_dir / "artifacts"
    if art.exists():
        for f in art.iterdir():
            if f.suffix == ".json":
                try: artifacts[f.stem] = json.loads(f.read_text())
                except Exception: pass
            elif f.suffix == ".csv":
                artifacts[f.stem] = f.read_text()
    # audit_log.json
    p = run_dir / "audit_log.json"
    if p.exists():
        try: artifacts["audit_log"] = json.loads(p.read_text())
        except Exception: pass
    # metrics.json
    p2 = run_dir / "metrics.json"
    if p2.exists():
        try: artifacts["metrics"] = json.loads(p2.read_text())
        except Exception: pass
    return artifacts


def _clean_report(text: str) -> str:
    """Extract numeric financial claims from text while ignoring dates, times, window labels, and list bullets."""
    cleaned = re.sub(r"\b\d{4}-\d{2}-\d{2}\b", " ", text or "")
    cleaned = re.sub(r"\b\d{1,2}/\d{1,2}/\d{2,4}\b", " ", cleaned)
    cleaned = re.sub(r"\b\d{1,2}:\d{2}(?::\d{2})?\b", " ", cleaned)
    cleaned = re.sub(r"\b52[- ]?(?:week|wk|w)\b", " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\b(?:nifty\s*50|sensex\s*30|bse\s*500|rsi[- (]*14\)?|sma[- ]?(?:20|50|200))\b", " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"(?m)^\s*\d+[.)]\s+", " ", cleaned)
    return re.sub(r"\b\d+(?:mo|y|d|m|D)\b", "", cleaned)


def _collect_artifact_scalars(obj: object, out: list[float]) -> None:
    """Recursively collect finite numbers from artifact dicts and lists."""
    if isinstance(obj, bool):
        return
    if isinstance(obj, (int, float)):
        import math
        v = float(obj)
        if math.isfinite(v):
            out.append(v)
    elif isinstance(obj, dict):
        for val in obj.values():
            _collect_artifact_scalars(val, out)
    elif isinstance(obj, list):
        for item in obj[-100:]:
            _collect_artifact_scalars(item, out)


def _read_json_dict(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text())
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _read_json_list(path: Path) -> list:
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text())
        return data if isinstance(data, list) else []
    except Exception:
        return []


def merge_evidence(metrics: dict, incoming: dict) -> None:
    """Preserve independent symbols while replacing a refreshed snapshot as a unit."""
    for key, value in incoming.items():
        if key in ("market", "fundamentals") and isinstance(value, dict):
            metrics.setdefault(key, {}).update(value)
        else:
            metrics[key] = value


def record_tool_artifacts(run_dir: Path | None, tool_name: str, raw_content: str, args: dict | None = None) -> None:
    """Persist numeric scalars & audit records from executed tools into run_dir/artifacts/."""
    if run_dir is None or not run_dir.exists() or not raw_content:
        return
    try:
        data = json.loads(raw_content)
    except Exception:
        return
    if not isinstance(data, dict) or data.get("error"):
        return

    import math
    art_dir = run_dir / "artifacts"
    art_dir.mkdir(parents=True, exist_ok=True)
    metrics_path = art_dir / "metrics.json"
    audit_path = art_dir / "audit_log.json"

    metrics = _read_json_dict(metrics_path)
    audit_entries = _read_json_list(audit_path)
    wrote_metrics = False
    wrote_audit = False

    if tool_name == "market_data":
        bars = [b for b in (data.get("bars") or []) if isinstance(b, dict)]
        sym = str(data.get("symbol") or "market").replace("^", "_")
        prefix = f"md_{sym}"
        last_close = data.get("last_close")
        if isinstance(last_close, (int, float)) and math.isfinite(float(last_close)):
            metrics[f"{prefix}_last_close"] = round(float(last_close), 2)
            metrics["last_close"] = round(float(last_close), 2)
            wrote_metrics = True
        if bars:
            closes = [float(b["close"]) for b in bars if isinstance(b.get("close"), (int, float)) and math.isfinite(float(b["close"]))]
            highs = [float(b["high"]) for b in bars if isinstance(b.get("high"), (int, float)) and math.isfinite(float(b["high"]))]
            lows = [float(b["low"]) for b in bars if isinstance(b.get("low"), (int, float)) and math.isfinite(float(b["low"]))]
            if closes:
                first_c, last_c = closes[0], closes[-1]
                prev_c = closes[-2] if len(closes) >= 2 else last_c
                metrics[f"{prefix}_bar_count"] = len(bars)
                metrics[f"{prefix}_period_change_pct"] = round(((last_c - first_c) / first_c) * 100.0, 2) if first_c else 0.0
                metrics[f"{prefix}_day_change_pct"] = round(((last_c - prev_c) / prev_c) * 100.0, 2) if prev_c else 0.0
                if highs:
                    metrics[f"{prefix}_period_high"] = round(max(highs), 2)
                if lows:
                    metrics[f"{prefix}_period_low"] = round(min(lows), 2)
                wrote_metrics = True

    elif tool_name == "stock_fundamentals":
        # The provider can omit the ticker. Scope derived numbers to the actual request.
        from src.trading.ticker import normalize
        target = (args or {}).get("symbol") or data.get("symbol")
        fund_metrics = metrics
        if target:
            ticker = normalize(target)
            section = (args or {}).get("section", "info")
            fund_metrics = metrics.setdefault(f"fund_{ticker}_{section}", {})
        for k, v in data.items():
            if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)):
                fund_metrics[f"fund_{k}"] = float(v)
                wrote_metrics = True
        mcap = data.get("marketCap")
        if isinstance(mcap, (int, float)) and math.isfinite(float(mcap)) and float(mcap) > 0:
            fund_metrics["fund_marketCap_cr"] = round(float(mcap) / 1e7, 2)
            fund_metrics["fund_marketCap_lakh_cr"] = round(float(mcap) / 1e12, 2)
            wrote_metrics = True
        dy = data.get("dividendYield")
        if isinstance(dy, (int, float)) and math.isfinite(float(dy)):
            fund_metrics["fund_dividendYield_pct"] = round(float(dy) * 100.0, 2) if float(dy) < 0.05 else round(float(dy), 2)
            wrote_metrics = True
        cur_p = data.get("currentPrice")
        tgt_p = data.get("targetMeanPrice")
        hi52 = data.get("fiftyTwoWeekHigh")
        if isinstance(cur_p, (int, float)) and float(cur_p) > 0:
            if isinstance(tgt_p, (int, float)) and float(tgt_p) > 0:
                fund_metrics["fund_upside_pct"] = round(((float(tgt_p) - float(cur_p)) / float(cur_p)) * 100.0, 2)
            if isinstance(hi52, (int, float)) and float(hi52) > 0:
                fund_metrics["fund_drawdown_52w_pct"] = round(((float(hi52) - float(cur_p)) / float(hi52)) * 100.0, 2)
            wrote_metrics = True
        if isinstance(data.get("data"), dict):
            stmt_nums: list[float] = []
            _collect_artifact_scalars(data["data"], stmt_nums)
            if stmt_nums:
                cr_nums = [round(v / 1e7, 2) for v in stmt_nums if abs(v) >= 1e7]
                existing_stmt = fund_metrics.get("fund_stmt_values") or []
                fund_metrics["fund_stmt_values"] = (list(existing_stmt) + stmt_nums[:80] + cr_nums[:80])[-160:]
                wrote_metrics = True

    elif tool_name == "paper_audit_log":
        entries = data.get("entries") or []
        if isinstance(entries, list) and entries:
            audit_entries.extend(entries)
            metrics["audit_count"] = len(audit_entries)
            wrote_audit = True
            wrote_metrics = True

    elif tool_name == "paper_trade":
        if data.get("status") == "filled":
            for k in ("qty", "exec_price", "total_fees", "cash", "brokerage", "stt", "stamp_duty", "dp_charge", "gst", "slippage"):
                v = data.get(k)
                if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)):
                    metrics[f"trade_{k}"] = float(v)
                    wrote_metrics = True
            audit_entries.append({"event": "ORDER", "detail": data})
            wrote_audit = True

    elif tool_name == "fetch_mentioned_data":
        merge_evidence(metrics, {k: data[k] for k in ("market", "fundamentals", "portfolio") if k in data})
        wrote_metrics = True
    elif tool_name in ("backtest", "run_backtest_action"):
        if data.get("metrics"):
            metrics.update(data["metrics"])
            wrote_metrics = True
        bt_dir = data.get("run_dir")
        if isinstance(bt_dir, str) and bt_dir:
            bt_path = Path(bt_dir)
            bt_metrics = _read_json_dict(bt_path / "metrics.json") or _read_json_dict(bt_path / "artifacts" / "metrics.json")
            if bt_metrics:
                metrics.update(bt_metrics)
                wrote_metrics = True

    if wrote_metrics:
        metrics_path.write_text(json.dumps(metrics, indent=2, default=str))
    if wrote_audit:
        audit_path.write_text(json.dumps(audit_entries, indent=2, default=str))


def merge_artifact_dirs(source_dirs: list[Path | None], dest_dir: Path) -> None:
    """Merge metrics.json, audit_log.json, and CSV artifacts from worker run dirs into dest_dir/artifacts/."""
    merged_metrics: dict = _read_json_dict(dest_dir / "artifacts" / "metrics.json")
    merged_audit: list = _read_json_list(dest_dir / "artifacts" / "audit_log.json")
    copied_csvs: dict[str, str] = {}
    for sdir in source_dirs:
        if not sdir or not sdir.exists():
            continue
        m = _read_json_dict(sdir / "artifacts" / "metrics.json") or _read_json_dict(sdir / "metrics.json")
        if m:
            merge_evidence(merged_metrics, m)
        a = _read_json_list(sdir / "artifacts" / "audit_log.json") or _read_json_list(sdir / "audit_log.json")
        if a:
            for entry in a:
                if entry not in merged_audit:
                    merged_audit.append(entry)
        for csv_dir in (sdir / "artifacts", sdir):
            if csv_dir.exists():
                for csv_file in csv_dir.glob("*.csv"):
                    try:
                        copied_csvs[csv_file.name] = csv_file.read_text()
                    except Exception:
                        pass
    if merged_metrics or merged_audit or copied_csvs:
        art = dest_dir / "artifacts"
        art.mkdir(parents=True, exist_ok=True)
        if merged_metrics:
            (art / "metrics.json").write_text(json.dumps(merged_metrics, indent=2, default=str))
        if merged_audit:
            (art / "audit_log.json").write_text(json.dumps(merged_audit, indent=2, default=str))
        for fname, content in copied_csvs.items():
            (art / fname).write_text(content)


def _evidence_values(obj, path=""):
    import math
    if isinstance(obj, dict):
        for key, value in obj.items():
            yield from _evidence_values(value, f"{path}.{key}")
    elif isinstance(obj, list):
        for index, value in enumerate(obj):
            yield from _evidence_values(value, f"{path}[{index}]")
    elif isinstance(obj, (float, int)) and not isinstance(obj, bool) and math.isfinite(obj):
        yield path, float(obj)


_LABELS = {
    "nav": r"total_nav|\.nav$",
    "cash": r"cash$",
    "prev close": r"prev_close$",
    "close": r"last_close$|\.close$|currentPrice$",
    "closed at": r"last_close$|\.close$",
    "target": r"targetMeanPrice$",
    "profit": r"pnl|profit",
    "revenue": r"revenue",
    "debt": r"debt",
    "market cap": r"marketcap",
    "sharpe": r"sharpe",
    "drawdown": r"drawdown",
    "win rate": r"win_rate",
    "rsi": r"rsi",
    "fees": r"total_fees|fees.total",
    "stt": r"stt$",
    "return": r"return_pct|change_pct",
    "risk cap": r"max_position_inr",
    "price": r"price$|last_close$|\.close$",
}


def verify_report(report: str, artifacts: dict) -> dict:
    """Match individual numeric claims to recorded values, keeping their evidence paths."""
    text = _clean_report(report)
    evidence = list(_evidence_values({k: artifacts.get(k) for k in ("metrics", "audit_log")}))
    claims = []
    has_market_symbols = any("md_" in path for path, _ in evidence)
    for token in re.finditer(r"-?\d+(?:,\d{2,3})*(?:\.\d+)?(?:e[+-]?\d+)?", text, re.I):
        value = float(token.group().replace(",", ""))
        prefix = text[:token.start()].split("\n")[-1][-100:]
        label = next((key for key in _LABELS if re.search(
            rf"\b{key}\b(?:\s+(?:is|of|at|was|inr))?[\s:*₹=+]*$", prefix, re.I
        )), "")
        symbols = re.findall(r"\b[A-Z0-9&-]+\.(?:NS|BO)\b", prefix, re.I)
        symbol = symbols[-1].upper() if symbols else ""
        paths = []
        for path, observed in evidence:
            if path.endswith(("fetched_at", "engine_version", "timestamp")):
                continue
            if label and not re.search(_LABELS[label], path, re.I):
                continue
            if symbol and (".NS" in path or ".BO" in path) and symbol not in path:
                continue
            if symbol and path == ".metrics.last_close" and has_market_symbols:
                continue
            if abs(observed - value) <= 0.005000001:
                paths.append(path.lstrip("."))
        claims.append({"value": value, "label": label, "sources": paths[:5]})
    unmatched = [claim["value"] for claim in claims if not claim["sources"]]
    total = len(claims)
    matched = total - len(unmatched)
    return {"verified": not unmatched and total > 0, "matched": matched, "total": total,
            "claims": claims, "mismatches": unmatched[:5],
            "reason": f"{matched}/{total} numeric claims supported" if total else "no numeric claims"}


def grounding_check(final_answer: str, run_dir: Path) -> dict:
    """Run grounding check against a run directory."""
    if not run_dir.exists():
        return {"verified": False, "reason": "run_dir_missing", "mismatches": ["run directory does not exist"]}
    artifacts = load_artifacts(run_dir)
    result = verify_report(final_answer, artifacts)
    if not artifacts:
        result["reason"] = "no_artifacts"
    return result
