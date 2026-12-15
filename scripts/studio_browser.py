"""Run against a Studio server. Exercises only synthetic views, without user records."""

import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

output = Path("artifacts/studio")
output.mkdir(parents=True, exist_ok=True)
base = os.environ.get("STUDIO_URL", "http://127.0.0.1:8000/studio")
sections = {
    "markets": "Watchlist & screener",
    "explain": "How the analysts voted",
    "risk": "Daily return correlations",
    "optimize": "Walk-forward validation",
    "health": "Feed audit",
}
with sync_playwright() as pw:
    browser = pw.chromium.launch()
    for width, height in [(1440, 1000), (390, 844)]:
        context = browser.new_context(viewport=dict(width=width, height=height), record_video_dir=str(output))
        page = context.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(base)
        for theme in ("light", "dark"):
            if page.evaluate("document.documentElement.classList.contains('dark')") != (theme == "dark"):
                page.locator("#theme").click()
            for tab, heading in sections.items():
                page.locator(f'nav a[href="#{tab}"]').click()
                expect(page.get_by_role("heading", name=heading, exact=True)).to_be_visible(timeout=90000)
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth+1")
                expect(page.locator("#notice")).to_be_empty()
                if tab == "markets":
                    plot = page.locator("#studio-graph")
                    tip = page.locator(".ti-inspector")
                    plot.hover()
                    expect(tip).to_be_visible()
                    plot.click()
                    page.mouse.move(0, 0)
                    expect(tip).to_be_visible()
                    plot.press("Escape")
                    expect(tip).to_be_hidden()
                    page.get_by_role("button", name="Zoom in").click()
                    expect(page.locator(".ti-pan")).to_be_visible()
                    page.get_by_role("button", name="Reset visible range").click()
                    expect(page.locator(".ti-pan")).to_be_hidden()
                    series = page.locator(".ti-key").first
                    series.click()
                    expect(series).to_have_attribute("aria-pressed", "false")
                    series.click()
                    for period in ["5D", "6M"]:
                        page.get_by_role("button", name=period, exact=True).click()
                        expect(page.locator(".ti-plot-tools")).to_have_count(1)
                        expect(plot).to_be_visible()
                    page.evaluate("window.scrollTo(0, 0)")
                if tab == "risk":
                    page.locator("#shock").fill("-25")
                    expect(page.locator("#stress")).to_contain_text("-25.00%")
                if tab == "optimize":
                    page.locator('[name="fast"]').fill("8,12")
                    page.locator("#grid button").click()
                    expect(page.locator(".metric").first.locator("strong")).to_have_text("32", timeout=90000)
                page.screenshot(path=output / f"{tab}-{width}-{theme}.png", full_page=True)
                if width == 1440 and theme == "light":
                    page.pdf(path=output / f"{tab}.pdf", format="A4", landscape=True)
        assert not errors, errors
        context.close()
    browser.close()
