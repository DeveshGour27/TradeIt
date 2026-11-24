"""Context builder: system prompt + skills + catalog."""
from src.agent.tool_loading import prepare_catalog

def build_system_prompt(catalog, skills_text=""):
    return ("You are a trading research assistant for Indian markets (NSE/BSE). "
            "Use tools when needed. Be concise. All prices in INR.\n"
            "Skills:\n" + (skills_text or "(none)") + "\n"
            "Tool catalog (use load_tools to get full schemas):\n" + catalog.catalog_text())

def build_messages(user_msg, history, catalog, skills_text=""):
    sys_prompt = build_system_prompt(catalog, skills_text)
    msgs = [{"role": "system", "content": sys_prompt}]
    msgs += (history or [])
    msgs.append({"role": "user", "content": user_msg})
    return msgs
