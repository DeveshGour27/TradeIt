"""Evidence handoff: PM synthesizes without re-fetching."""
import json

def build_handoff(reports: list[dict]) -> str:
    parts = []
    for r in reports:
        parts.append(f"## {r['role']}\n{r.get('content','')[:2000]}")
    return "\n\n".join(parts)

def pm_prompt(handoff_text: str) -> str:
    return (f"Synthesize the following analyst reports into a final verdict. "
            f"Do NOT re-fetch data; use only the evidence below.\n\n{handoff_text}")
