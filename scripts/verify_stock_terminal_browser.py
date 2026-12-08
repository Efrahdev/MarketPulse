"""Browser release gate for the All Stocks terminal (run against a restarted local preview).
Install Playwright into the dev environment only. Uses installed Chrome; does not modify data.
"""
import argparse
import json
import math
import re
import time
from pathlib import Path
from playwright.sync_api import sync_playwright

def check(condition, message):
    if not condition:
        raise AssertionError(message)
    print("PASS:", message, flush=True)

def contrast(a,b):
    def lum(c):
        c=c.strip().lstrip("#")
        xs=[int(c[i:i+2],16)/255 for i in (0,2,4)]
        xs=[x/12.92 if x<=.04045 else ((x+.055)/1.055)**2.4 for x in xs]
        return sum(x*y for x,y in zip(xs,[.2126,.7152,.0722]))
    x,y=sorted([lum(a),lum(b)])
    return (y+.05)/(x+.05)

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--base",default="http://127.0.0.1:8766")
    p.add_argument("--out",default="runtime/performance/all_stocks_v6")
    p.add_argument("--channel",default="chrome")
    args=p.parse_args()
    out=Path(args.out);out.mkdir(parents=True,exist_ok=True)
    evidence=[];errors=[];assets=[];rotation=[]
    with sync_playwright() as pw:
        browser=pw.chromium.launch(channel=args.channel,headless=True)
        context=browser.new_context(viewport={"width":1217,"height":900},device_scale_factor=1)
        page=context.new_page()
        def capture(response):
            if "/api/rotation/workspace?" in response.url and response.ok:
                try:rotation.append(response.json())
                except Exception:pass
            if "/static/js/" in response.url and not response.ok:assets.append([response.status,response.url])
        page.on("response",capture)
        page.on("pageerror",lambda error:errors.append(str(error)))
        page.on("console",lambda msg:errors.append(msg.text) if msg.type=="error" else None)
        page.on("requestfailed",lambda req:assets.append([req.failure,req.url]) if "/static/js/" in req.url else None)
        started=time.perf_counter()
        page.goto(args.base+"/#stocks",wait_until="domcontentloaded")
        page.locator(".mp-terminal .st-row").first.wait_for(timeout=60000)
        cold=(time.perf_counter()-started)*1000
        page.locator(".mp-rotation-clock[data-rotation-session]").wait_for(timeout=60000)
        check(all(x in page.locator("#nav").inner_text() for x in ["Rotation","Sectors","All Stocks","End of day","Setup"]),"all dashboard navigation tabs loaded")
        check(not page.locator(".view-stocks .detail").count(),"All Stocks contains no individual stock card")
        check(bool(rotation),"actual Rotation response captured")
        snapshot=rotation[-1]["workspace"]
        check(page.locator(".mp-rotation-clock").get_attribute("data-rotation-session")==snapshot["row"]["session"],"displayed Rotation session matches API")
        print("Rotation snapshot:",snapshot["row"],flush=True)
        check(bool(snapshot["stocks"]),"Rotation stock readings available")
        metrics=page.evaluate("""() => Array.from(document.querySelectorAll('.st-row[data-symbol]')).map(r=>({symbol:r.dataset.symbol,values:Object.fromEntries(Array.from(r.querySelectorAll('[data-rotation-field]')).map(c=>[c.dataset.rotationField,c.dataset.value]))}))""")
        fields={"gem":"group_emergence","mom":"momentum","rs5":"rs5_pct","rs20":"rs20_pct"}
        matched=0
        for row in metrics:
            actual=snapshot["stocks"].get(row["symbol"],{})
            for k,v in fields.items():
                n=actual.get(v)
                if isinstance(n,(int,float)) and math.isfinite(n):
                    check(row["values"][k]!="" and math.isclose(float(row["values"][k]),n,abs_tol=1e-8),row["symbol"]+" "+v+" matches published data")
                    matched+=1
        check(matched>0,"visible Rotation cells contain real numeric values")
        for width,height in [(1217,900),(1880,1000),(1920,1080),(390,844),(360,800)]:
            page.set_viewport_size({"width":width,"height":height})
            for mode in ["light","dark"]:
                if not page.locator("html").evaluate("(e,mode)=>e.classList.contains('mp-'+mode)",mode):
                    page.locator("#themeBtn").click()
                page.wait_for_function("(mode)=>document.documentElement.classList.contains('mp-'+mode)",arg=mode)
                page.wait_for_timeout(250)
                page.wait_for_function("(compact)=>document.querySelector('.mp-terminal').classList.contains('mp-terminal-mobile')===compact",arg=width<=760)
                info=page.evaluate("""() => {
                    const t=document.querySelector('.mp-terminal'), sc=t.querySelector('.st-scroll'), row=t.querySelector('.st-row');
                    const css=getComputedStyle(t);
                    return {dom:document.querySelectorAll('*').length,rows:t.querySelectorAll('.st-row').length,
                        total:Number(t.querySelector('[aria-rowcount]').getAttribute('aria-rowcount'))-2,
                        symbol:row.firstElementChild.getBoundingClientRect().width,
                        oi:row.querySelector('.oid').getBoundingClientRect().width,
                        rowHeight:row.getBoundingClientRect().height,
                        valueFont:parseFloat(getComputedStyle(row.children[3]).fontSize),
                        symbolFont:parseFloat(getComputedStyle(row.querySelector(".sym")).fontSize),
                        sectorFont:parseFloat(getComputedStyle(row.querySelector(".sym-cell .sub")).fontSize),
                        clocksInToolbar:!!t.querySelector(".mp-terminal-tools .mp-clocks .mp-rotation-clock"),
                        noLargeTitle:!t.querySelector(".mp-terminal-title"),
                        oiRed:css.getPropertyValue("--mp-oi-negative").trim(),
                        pulseCoverage:row.querySelector(".mp-oi-plot").getBoundingClientRect().width/row.querySelector(".oid").getBoundingClientRect().width,
                        pulseColumnShare:row.querySelector(".oid").getBoundingClientRect().width/row.getBoundingClientRect().width,
                        openCloseBackground:getComputedStyle(row.children[4]).backgroundColor,
                        columnWidths:Array.from(row.children).map(c=>c.getBoundingClientRect().width),
                        mobileLabels:Array.from(row.children).every(c=>!!c.dataset.label),
                        squareGeometry:Array.from(t.querySelectorAll(".mp-oi-plot")).every(svg=>{const m=svg.getScreenCTM();return m&&Math.abs(Math.abs(m.a)-Math.abs(m.d))<0.01&&Math.abs(m.a)>0}),
                        mobileSortVisible:t.querySelector(".mp-mobile-sort").getBoundingClientRect().height>0,
                        pulsePathBound:Array.from(t.querySelectorAll(".mp-oi-plot")).every(svg=>svg.querySelectorAll("path").length<=7),
                        pulseLabelCount:t.querySelectorAll(".mp-pulse-legend .mp-legend-item").length,
                        compactWidths:[3,4,5,8,9].map(i=>row.children[i].getBoundingClientRect().width),
                        numericAlignment:[3,4,5,6,7,8,9].every(i=>getComputedStyle(row.children[i]).textAlign==="right"),
                        categoricalAlignment:[1,2,10].every(i=>getComputedStyle(row.children[i]).textAlign==="center"),
                        locationDistances:t.querySelectorAll(".st-row .pdt-p").length,
                        horizontalOverflow:Math.max(0,sc.scrollWidth-sc.clientWidth),
                        pulseBadges:t.querySelectorAll('.oid-s,.oid-n,.oid-tag').length,
                        rowBackgrounds:Array.from(t.querySelectorAll('.st-row')).map(x=>getComputedStyle(x).backgroundColor),
                        rowShadow:getComputedStyle(row).boxShadow,
                        palette:Object.fromEntries(['--mp-row','--mp-row-alt','--mp-label','--mp-positive','--mp-negative','--mp-active'].map(k=>[k,css.getPropertyValue(k).trim()])),
                        api:performance.getEntriesByType('resource').filter(x=>x.name.includes('/api/')).map(x=>({url:x.name,ms:Math.round(x.duration),status:x.responseStatus}))};
                }""")
                page.screenshot(path=str(out/f"stocks_{width}_{mode}.png"),full_page=True)
                if width>760:
                    check(145<=info["symbol"]<=280,f"{mode} {width}: proportionate symbol column")
                    check(info["oi"]>=183,f"{mode} {width}: expanded OI column")
                    check(info["rowHeight"]==46,f"{mode} {width}: consistent desktop row height")
                    check(max(info["compactWidths"])<=140,f"{mode} {width}: proportionate numeric columns")
                    check(info["pulseCoverage"]>=.95 and info["pulseColumnShare"]<=.25,f"{mode} {width}: no oversized or empty OI column")
                    check(info["valueFont"]>=13 and abs(info["symbolFont"]-info["valueFont"]+1)<0.2,f"{mode} {width}: readable values, slightly smaller symbols")
                    if width>=1880:
                        check(info["valueFont"]>=15.5 and info["symbolFont"]>=14.5,f"{mode} {width}: wide-screen type scales up")
                    check(info["openCloseBackground"] in ["rgba(0, 0, 0, 0)","transparent"],f"{mode} {width}: unshaded O-to-C")
                    check(info["numericAlignment"],f"{mode} {width}: right-aligned numeric cells")
                    check(info["categoricalAlignment"],f"{mode} {width}: centred categorical cells")
                else:
                    check(info["rowHeight"]==180,f"{mode} {width}: compact mobile row height")
                    check(info["mobileLabels"] and info["mobileSortVisible"],f"{mode} {width}: mobile labels and sorting")
                check(info["sectorFont"]>=11.5,f"{mode} {width}: sector description remains legible")
                check(info["clocksInToolbar"] and info["noLargeTitle"],f"{mode} {width}: compact toolbar contains both clocks")
                check(info["oiRed"] in ["#972c42","#d07889"],f"{mode} {width}: maroon OI reductions")
                check(info["squareGeometry"],f"{mode} {width}: square glyphs retain equal aspect ratio")
                check(info["pulsePathBound"],f"{mode} {width}: at most seven SVG paths per instrument")
                check(info["pulseLabelCount"]==7,f"{mode} {width}: complete OI legend")
                check(info["locationDistances"]==0,f"{mode} {width}: location has no point distances")
                check(info["rows"]<=45 and info["rows"]<info["total"],f"{mode} {width}: virtualised rows")
                check(info["dom"]<4500,f"{mode} {width}: bounded DOM")
                check(info["pulseBadges"]==0,f"{mode} {width}: OI pulse is squares only")
                if mode=="light":
                    check(all(x=="rgb(255, 255, 255)" for x in info["rowBackgrounds"]),f"{mode} {width}: pure white rows")
                    check("inset" in info["rowShadow"],f"{mode} {width}: subtle inset depth")
                check(info["horizontalOverflow"]<=5,f"{mode} {width}: no horizontal overflow")
                for fg in ["--mp-label","--mp-positive","--mp-negative","--mp-active"]:
                    for bg in ["--mp-row","--mp-row-alt"]:
                        check(contrast(info["palette"][fg],info["palette"][bg])>=4.5,f"{mode}: {fg} contrast against {bg}")
                evidence.append({"viewport":width,"theme":mode,**info})
        page.set_viewport_size({"width":1920,"height":1080})
        page.wait_for_function("()=>!document.querySelector('.mp-terminal').classList.contains('mp-terminal-mobile')")
        sc=page.locator(".mp-terminal .st-scroll")
        sc.evaluate("(e)=>e.scrollTop=e.scrollHeight")
        page.wait_for_function("()=>{const t=document.querySelector('.mp-terminal [aria-rowcount]');return [...t.querySelectorAll('.st-row')].some(r=>r.getAttribute('aria-rowindex')===t.getAttribute('aria-rowcount'));}")
        check(True,"virtual scroll reaches final instrument")
        sc.evaluate("(e)=>e.scrollTop=0")
        page.wait_for_timeout(100)
        candidate=next((r for r in metrics if r["values"].get("mom") and r["values"].get("rs5")),None)
        check(candidate is not None,"stock available for compound filter test")
        sym=candidate["symbol"]
        search=page.locator(".mp-terminal input[type=search]")
        search.fill(sym)
        page.locator(".st-row[data-symbol='"+sym+"']").wait_for()
        page.locator("button[aria-label='Filter Momentum']").click()
        page.locator(".mp-filter-pop input[aria-label='Minimum']").fill(str(float(candidate["values"]["mom"])+1))
        page.locator(".mp-filter-pop button",has_text="Apply").click()
        page.wait_for_function("(sym)=>!document.querySelector('.st-row[data-symbol='+JSON.stringify(sym)+']')",arg=sym)
        check(True,"numeric filter excludes a stock above its actual score")
        page.locator("button[aria-label='Remove Momentum filter']").click()
        page.locator(".st-row[data-symbol='"+sym+"']").wait_for()
        check(True,"clearing filter restores stock")
        with page.expect_popup() as popup:
            page.locator(".st-row[data-symbol='"+sym+"'] .sym").click()
        detail=popup.value
        detail.wait_for_url("**/#stock?**",timeout=30000)
        detail.locator(".view-stock .detail").wait_for(timeout=60000)
        check(not detail.locator(".mp-terminal").count(),"stock opens independent workspace")
        detail.close()
        with page.expect_popup() as popup:
            page.locator(".st-row[data-symbol='"+sym+"'] .mp-chart-link").click()
        chart=popup.value
        chart.wait_for_url("**/chart?**",timeout=30000)
        check(True,"chart opens separately")
        chart.close()
        page.locator("#nav a[href='#sectors']").click()
        sector=page.locator(".sx-row[data-k]").first
        sector.wait_for(timeout=60000)
        sector.click()
        industry=page.locator(".sx-sub .sx-row.ind").first
        industry.wait_for()
        industry.click()
        member=page.locator(".mp-industry-members a").first
        member.wait_for()
        with page.expect_popup() as popup:
            member.click()
        member_detail=popup.value
        member_detail.wait_for_url("**/#stock?**",timeout=30000)
        member_detail.locator(".view-stock").wait_for(timeout=60000)
        member_detail.close()
        check(True,"sector to industry to independent stock navigation")
        page.locator("#nav a[href='#stocks']").click()
        page.locator(".mp-terminal").wait_for()
        page.locator(".mp-terminal input[type=search]").fill("")
        page.wait_for_function("()=>document.querySelectorAll('.mp-terminal .st-row').length>5")
        # Browser-side wall clock, through two animation frames, not Playwright round-trip time.
        timings=page.evaluate("""async () => {
            const frame=()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
            const run=async(sel)=>{const start=performance.now();document.querySelector(sel).click();await frame();return Math.round((performance.now()-start)*10)/10;};
            const nav=[],sort=[],theme=[];
            for(let i=0;i<5;i++){
                document.querySelector('#nav a[href="#sectors"]').click();await frame();
                nav.push(await run('#nav a[href="#stocks"]'));
                sort.push(await run('.mp-terminal .st-head .mp-colhead:nth-child(8) .th'));
                theme.push(await run('#themeBtn'));
            }
            return {warmNavigation:nav,sort,theme};
        }""")
        print("Browser interaction timings (ms):",json.dumps(timings),flush=True)
        check(not errors,"no uncaught JavaScript exceptions or console errors")
        check(not assets,"no failed JavaScript asset requests")
        report={"coldNavigationToRowsMs":round(cold,1),"snapshot":snapshot["row"],"metricsMatched":matched,"interactionMs":timings,"views":evidence,"pageErrors":errors,"assetErrors":assets}
        (out/"report.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
        print("Browser report:",out/"report.json",flush=True)
        browser.close()

if __name__=="__main__":
    main()
