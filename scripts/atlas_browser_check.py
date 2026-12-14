"""Browser release gate for the Forward Atlas tab (run against a restarted local preview; reads only).

Uses the installed Chrome through an existing Playwright in the dev environment (installs nothing). For each
viewport (1217, 1920, 390, 360 wide) and theme (dark, light) it opens /#atlas through the real app, its asset
routes and unchanged content security policy, then checks:
  the tab shows either the published map or the server's stated reason (never a blank tab)
  when a map is served: the sector ladder lists every sector the API published, both axis titles are present,
  no score is shown as a percentage, arrow keys move the freeze (latest-only map: one freeze, replay
  disabled, arrows stay on it), Evidence opens and closes
  no console error, no CSP violation, no failed /static/ asset, no horizontal overflow
It also times the cold open and a warm return to the tab (Rotation -> Atlas), and writes screenshots and a JSON
receipt under runtime/performance/atlas/ (git-ignored).

  .\\.venv\\Scripts\\python.exe -B scripts\\atlas_browser_check.py
  .\\.venv\\Scripts\\python.exe -B scripts\\atlas_browser_check.py --base http://127.0.0.1:8766
Exit 0 when every check passes, 1 otherwise.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import time
import urllib.request

VIEWPORTS = ((1217, 900), (1920, 1080), (390, 844), (360, 780))
THEMES = ("dark", "light")
FAILS = []


def check(ok, message):
    print(("PASS: " if ok else "FAIL: ") + message, flush=True)
    if not ok:
        FAILS.append(message)


def get_json(url):
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def main():
    from playwright.sync_api import sync_playwright
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", default="http://127.0.0.1:8766")
    ap.add_argument("--out", default="runtime/performance/atlas")
    ap.add_argument("--channel", default="chrome")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    code, status = get_json(args.base + "/api/rotation/atlas/status")
    state = status.get("atlas", {}).get("state")
    served, payload = (get_json(args.base + "/api/rotation/atlas") if state == "ready" else (503, None))
    print("Atlas status:", json.dumps({k: status.get("atlas", {}).get(k) for k in
                                        ("state", "last_session", "published_at", "source_fingerprint")}), flush=True)
    receipt = {"base": args.base, "status": status.get("atlas"), "runs": []}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=args.channel, headless=True)
        for (w, h) in VIEWPORTS:
            for theme in THEMES:
                tag = f"{w}x{h}-{theme}"
                ctx = browser.new_context(viewport={"width": w, "height": h})
                ctx.add_init_script(f"try{{localStorage.setItem('sp3.theme', JSON.stringify('{theme}'))}}catch(e){{}}")
                page = ctx.new_page()
                errors, assets = [], []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
                page.on("response", lambda r: assets.append([r.status, r.url]) if "/static/" in r.url and not r.ok else None)
                page.on("requestfailed", lambda r: assets.append([r.failure, r.url]) if "/static/" in r.url else None)
                page.add_init_script("""window.__csp=[];document.addEventListener('securitypolicyviolation',
                    e=>window.__csp.push(e.violatedDirective+' '+e.blockedURI));""")
                t0 = time.perf_counter()
                page.goto(args.base + "/#atlas", wait_until="domcontentloaded")
                if served == 200:
                    page.locator(".atlas #ladder .lr").first.wait_for(timeout=60000)
                else:
                    page.locator(".atlas #state:not([hidden]) .empty").wait_for(timeout=60000)
                cold = (time.perf_counter() - t0) * 1000
                run = {"view": tag, "cold_ms": round(cold)}
                theme_ok = page.evaluate(f"document.documentElement.classList.contains('mp-{theme}')")
                check(theme_ok, f"{tag}: theme applied")
                if served == 200:
                    n = page.locator(".atlas #ladder .lr").count()
                    check(n == len(payload["sectors"]), f"{tag}: ladder lists all {len(payload['sectors'])} published sectors ({n})")
                    check("Resilience (R, H40)" in page.inner_html(".atlas #field") and
                          "Relative strength (L, H20)" in page.inner_html(".atlas #field"), f"{tag}: both axis titles drawn")
                    check("%" not in (page.text_content(".atlas #field") or ""), f"{tag}: no axis value shown as a percentage")
                    if len(payload["freezes"]) == 1:     # latest-only release: one freeze, nothing to step or replay
                        latest = page.inner_text(".atlas #fzl")
                        check(page.locator(".atlas #fzd button").count() == 1, f"{tag}: the stepper holds one freeze")
                        check(page.locator(".atlas #fzPlay").is_disabled(), f"{tag}: replay is disabled")
                        page.locator(".atlas #field").click(position={"x": 5, "y": 5})
                        page.keyboard.press("ArrowLeft")
                        check(page.inner_text(".atlas #fzl") == latest, f"{tag}: left arrow stays on the latest freeze")
                    else:
                        before = page.inner_text(".atlas #fzd")
                        page.locator(".atlas #field").click(position={"x": 5, "y": 5})
                        page.keyboard.press("ArrowLeft")
                        check(page.inner_text(".atlas #fzd") != before, f"{tag}: left arrow moves to the previous freeze")
                        page.keyboard.press("ArrowRight")
                        check(page.inner_text(".atlas #fzd") == before, f"{tag}: right arrow returns to the latest freeze")
                    page.click(".atlas #tEv")
                    check(page.locator(".atlas #vEv").is_visible(), f"{tag}: Evidence opens")
                    page.click(".atlas #tRot")
                    check(page.locator(".atlas #vRot").is_visible(), f"{tag}: Rotation view returns")
                else:
                    msg = page.inner_text(".atlas #state")
                    check(bool(msg.strip()), f"{tag}: refused map shows the server's reason ({msg.strip()[:80]})")
                overflow = page.evaluate("document.scrollingElement.scrollWidth - window.innerWidth")
                check(overflow <= 1, f"{tag}: no horizontal overflow ({overflow}px)")
                t1 = time.perf_counter()
                page.goto(args.base + "/#rotation", wait_until="domcontentloaded")
                page.goto(args.base + "/#atlas", wait_until="domcontentloaded")
                page.locator(".atlas #ladder .lr, .atlas #state:not([hidden]) .empty").first.wait_for(timeout=60000)
                run["warm_ms"] = round((time.perf_counter() - t1) * 1000)
                csp = page.evaluate("window.__csp || []")
                check(not errors, f"{tag}: no console errors {errors[:3]}")
                check(not csp, f"{tag}: no content security policy violations {csp[:3]}")
                check(not assets, f"{tag}: every /static/ asset loaded {assets[:3]}")
                page.screenshot(path=str(out / f"atlas-{tag}.png"), full_page=True)
                run.update(errors=errors[:5], csp=csp[:5], assets=assets[:5])
                receipt["runs"].append(run)
                print(json.dumps(run), flush=True)
                ctx.close()
        browser.close()
    receipt["failures"] = FAILS
    (out / "receipt.json").write_text(json.dumps(receipt, indent=1), encoding="utf-8")
    print(f"{'FAILED ' + str(len(FAILS)) if FAILS else 'ALL PASSED'}; receipt in {out / 'receipt.json'}")
    return 1 if FAILS else 0


if __name__ == "__main__":
    raise SystemExit(main())
