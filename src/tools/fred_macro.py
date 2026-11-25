"""FRED macro data (free API key or CSV fallback)."""
import json
import os
import time
from pathlib import Path
from src.tools.base import BaseTool

CACHE_DIR = Path("data/cache")
CACHE_DIR.mkdir(parents=True, exist_ok=True)

class FredMacroTool(BaseTool):
    name = "fred_macro"
    description = "Fetch a FRED macro series (GDP, CPI, rates). Free API key or CSV fallback."
    parameters = {"type": "object", "properties": {"series_id": {"type": "string"}, "limit": {"type": "integer"}}, "required": ["series_id"]}
    readonly = True
    def execute(self, series_id="", limit=10, **kw):
        import httpx
        key = f"fred_{series_id}_{limit}"
        cache_file = CACHE_DIR / f"{key}.json"
        if cache_file.exists() and time.time() - cache_file.stat().st_mtime < 86400:
            return cache_file.read_text()
        api_key = os.getenv("FRED_API_KEY", "")
        try:
            if api_key:
                url = f"https://api.stlouisfed.org/fred/series/observations?series_id={series_id}&api_key={api_key}&file_type=json&limit={limit}&sort_order=desc"
                r = httpx.get(url, timeout=15)
                data = r.json()
                obs = [{"date": o["date"], "value": o["value"]} for o in data.get("observations", [])]
            else:
                url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}"
                r = httpx.get(url, timeout=15)
                lines = r.text.strip().split("\n")
                obs = []
                for line in lines[-limit:]:
                    parts = line.split(",")
                    if len(parts) == 2 and parts[1].strip() not in (".", ""):
                        obs.append({"date": parts[0], "value": parts[1].strip()})
            out = {"series_id": series_id, "observations": obs}
            cache_file.write_text(json.dumps(out))
            return json.dumps(out)
        except Exception as e:
            return json.dumps({"error": str(e)})
