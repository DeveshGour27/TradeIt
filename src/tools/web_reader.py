"""Fetch and extract text from a URL."""
import json
from src.tools.base import BaseTool

class WebReaderTool(BaseTool):
    name = "web_reader"
    description = "Fetch a URL and extract readable text."
    parameters = {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]}
    readonly = True
    def execute(self, url="", **kw):
        try:
            import httpx
            from bs4 import BeautifulSoup
            r = httpx.get(url, timeout=15, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"})
            soup = BeautifulSoup(r.text, "html.parser")
            for tag in soup(["script", "style", "nav", "footer"]):
                tag.decompose()
            text = soup.get_text(separator="\n", strip=True)
            return json.dumps({"url": url, "text": text[:6000]})
        except Exception as e:
            return json.dumps({"error": str(e)})
