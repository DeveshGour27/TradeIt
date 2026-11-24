"""Free web search via DuckDuckGo (ddgs)."""
import json
from src.tools.base import BaseTool

class WebSearchTool(BaseTool):
    name = "web_search"
    description = "Search the web via DuckDuckGo (free, no API key)."
    parameters = {"type": "object", "properties": {"query": {"type": "string"}, "max_results": {"type": "integer"}}, "required": ["query"]}
    readonly = True
    def execute(self, query="", max_results=5, **kw):
        try:
            from ddgs import DDGS
            with DDGS() as ddgs:
                results = list(ddgs.text(query, max_results=max_results))
            out = [{"title": r.get("title"), "url": r.get("href"), "snippet": r.get("body")} for r in results]
            return json.dumps(out)
        except Exception as e:
            return json.dumps({"error": str(e)})
