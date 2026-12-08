"""Browser end-to-end check of the Rotation tab (playwright + Chrome). Not part of the unit tests.

    python scripts/e2e_rotation.py http://127.0.0.1:8766 [path-to-chrome]

Checks: one Rotation entry and no Scan in the navigation; '#scan' lands on Rotation; /rotation redirects; each
view draws without a page error in both themes; selecting a radar mark opens the linked group panel; a stock
click opens a new browser tab (the canonical card), leaving this tab's view in place."""
import asyncio
import json
import os
import sys

from playwright.async_api import async_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8766"
CHROME = sys.argv[2] if len(sys.argv) > 2 else None


async def main():
    failures, errors = [], []

    def check(ok, what):
        print(("PASS " if ok else "FAIL ") + what, flush=True)
        if not ok:
            failures.append(what)
    async with async_playwright() as p:
        browser = await p.chromium.launch(**({"executable_path": CHROME} if CHROME else {}), args=["--no-sandbox"])
        for theme in ("dark", "light"):
            ctx = await browser.new_context(viewport={"width": 1440, "height": 1000})
            page = await ctx.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            if os.environ.get("E2E_NO_DAYS"):  # a test database without scans: the dashboard opens on no day
                async def meta(route):
                    r = await route.fetch()
                    j = await r.json()
                    j["days"] = []
                    await route.fulfill(response=r, body=json.dumps(j))
                await page.route("**/api/meta*", meta)
            await page.goto(BASE + "/")
            await page.evaluate(f"localStorage.setItem('sp3.theme', JSON.stringify('{theme}'))")
            await page.goto(BASE + "/#scan")
            await page.reload()
            await page.wait_for_selector(".view-rotation", timeout=20000)
            check(True, f"[{theme}] #scan lands on Rotation")
            nav = await page.eval_on_selector_all("#nav a", "els => els.map(e => e.textContent)")
            check(nav.count("Rotation") == 1 and "Scan" not in nav, f"[{theme}] navigation {nav}")
            for view, label in (("radar", "Market & radar"), ("explorer", "Sector & industry"), ("candidates", "Candidates")):
                await page.click(f".rt-head .seg button:has-text('{label}')")
                await page.wait_for_timeout(1200)
                body = await page.inner_text("#main")
                check("could not be drawn" not in body and "could not be loaded" not in body, f"[{theme}] {view} draws")
                await page.screenshot(path=f"e2e_rotation_{view}_{theme}.png", full_page=True)
            await page.click(".rt-head .seg button:has-text('Market & radar')")
            await page.wait_for_selector(".rt-mark")
            await page.click(".rt-mark >> nth=0")
            await page.wait_for_selector(".rt-gp", timeout=5000)
            check("g=" in page.url, f"[{theme}] radar selection opens the group panel and is kept in the address")
            await page.click(".rt-head .seg button:has-text('Candidates')")
            await page.wait_for_timeout(800)
            link = await page.query_selector(".rt-sym")
            if link:
                async with ctx.expect_page() as new:
                    await link.click()
                card = await new.value
                check("#stocks?" in card.url or "tray=" in card.url, f"[{theme}] stock click opens a new tab ({card.url[-60:]})")
                check("v=candidates" in page.url, f"[{theme}] this tab keeps its view")
            await ctx.close()
        r = await (await browser.new_context()).request.get(BASE + "/rotation?clock=daily", max_redirects=0)
        check(r.status == 302 and r.headers.get("location", "").startswith("/#rotation"), "/rotation redirects to the tab")
        await browser.close()
    check(not errors, f"no page errors {errors[:3]}")
    print(f"{len(failures)} failed")
    return 1 if failures else 0

sys.exit(asyncio.run(main()))
