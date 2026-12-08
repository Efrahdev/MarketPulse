// Pulse: vital signs (Location shows what the last candle changed), OI by sector (unusual OI in the selected candle
// and the strongest steady OI build-up from the Short-term strategy, on one fixed grid of sectors) and the top
// sectors up and down (ranked as the Sector scorecard ranks them).
import {
  state, D, A, RD, RA, winPicks, realOf, isMulti, gNow, evCount, evRead, windowLabel, cfg, st, val, mkt, candleLabel, idxs, series, xsNow, present, sectorRows, thinN, code, pill, intervalStreak, vitals,
  section, codeChip, udPair, legendKey, chipList, seg, ocChip, goSector, openStock, openStocksFor, go, hooks, h, v, mixc, ocPct, isNum, fmtSigned, rawSigned, fmtAdapt, fmtPx, fmt, pcs, hover, tip, icon, ICON,
} from './core.js';
import { spark, vitalChart, oiSectorChart, dotStrip, stack100, sectorOiChart } from './charts.js';
import { LOCB, LOC_BAND, s } from './util.js';
import { convictionCard } from './stocks.js';
import { liveRun } from './strategy.js';
import { sortSectors } from './sectors.js';
import { openTab, openVital, vfOk, vfCount } from './links.js';
import { pulsePatterns } from './oi.js';

export function renderPulse(el, later) {
  const uiKey = String(state.dayKey) + '|' + state.scope;
  if (oiUi.key !== uiKey) { oiUi.key = uiKey; oiUi.expanded.clear(); oiUi.sector = ''; }
  const a = A();
  el.replaceChildren(
    kick(1, 'Vital signs', vitalsHow(), h('span', { class: 'pc-sub', text: D().scans[a].eod ? 'Official NSE end-of-day figures' : winPicks() ? `Figures: the picked candle${isMulti() ? 's' : ''} only · lines: the day in grey, picked scans in colour` : `From the ${cfg().market_open} open to the selected scan · click a line to view that scan` }),
      // the scan log link lived on the Key changes card, removed 2 Dec 2026 (Arhaan)
      D().scans[a].i > 0 ? h('a', { class: 'pc-link pk-end', href: '#', onclick: (e) => { e.preventDefault(); hooks.openLog(); } }, 'Earlier scans', icon(ICON.arrowR, 13)) : null),
    vitalsStrip(a, later),
    // 2 Dec 2026 (Arhaan): the Unusual OI and Steady build-up lists and the old OI by sector chart became two
    // sector charts: Unusual OI by sector (the candle in view) and Steady OI by sector (the whole day so far)
    kick(2, 'OI by sector', h('span', { class: 'pc-sub', text: `Fixed sector order · Steady: newest Short-term run · Unusual: ${isMulti() ? 'the picked candles' : 'the selected candle'}` })),
    h('div', { class: 'osc-wrap' }, steadyBySector(later), unusualBySector(a, later)),
    // 2 Dec 2026 (Arhaan): the Key changes card is gone; its view lives in the Location tile of Vital signs
    kick(3, 'Top sectors'),
    h('section', { class: 'ptop solo', 'aria-label': 'Top sectors up and down' }, sectorMovers(a)),
    pulsePatterns(later),
  );
}

/** One heading style for every Pulse section: the numbered blue kicker. */
function kick(n, title, ...extra) {
  return h('div', { class: 'pk' }, h('h2', { class: 'mhead-k', text: `${String(n).padStart(2, '0')} / ${title}` }), ...extra.filter(Boolean));
}
// ---------------------------------------------------------------- OI intelligence: persistence spine and anomaly compass
// Qualification and data clocks remain with the existing Pulse and Short-term engines.
/** The fixed sector columns of the day, each with the names this chart puts in it. */
function oscColumns(groups) {
  const d = D(), cols = [], seen = new Set();
  for (const sec of d.layout.sectors) {
    if (state.scope === 'fo' && sec.sector === 'Unmapped') continue;
    const g = d.groups.sector[sec.sector];
    if (!g && !groups[sec.sector]) continue;
    seen.add(sec.sector);
    const x = g ? gNow(g, A()) : {};
    const k = groups[sec.sector] || { up: [], dn: [] };
    cols.push({ key: sec.sector, label: sec.sector, code: code(sec.sector), n: x.n ?? null, map_n: sec.map_n ?? null, up: k.up, dn: k.dn });
  }
  // a name whose sector is not in the day's map (should not happen) still shows, at the end
  for (const key of Object.keys(groups)) if (!seen.has(key)) cols.push({ key, label: key, code: code(key), n: null, up: groups[key].up, dn: groups[key].dn });
  return cols;
}

// Visual encodings only: all membership is decided upstream.
const oiUi = { key: '', expanded: new Set(), sector: '' };
const OI_TIERS = {
  up: ['#E3F3EC', '#9FDCC6', '#1A9E75', '#066347'],
  dn: ['#FBE6E5', '#F2ABA7', '#D93838', '#9E1919'],
};
function frequencyTier(n) {
  return !isNum(n) ? -1 : n >= 15 ? 3 : n >= 10 ? 2 : n >= 5 ? 1 : 0;
}
function scoreTier(n) { return n >= 95 ? 3 : n >= 90 ? 2 : n >= 85 ? 1 : 0; }
function signalCount(cols, key) { return cols.reduce((n, c) => n + c[key].length, 0); }
function tint(el, dir, tier) {
  el.classList.add(dir > 0 ? 'oi-plus' : 'oi-minus', 'oi-tier-' + tier);
  if (tier >= 0) el.style.setProperty('--signal', OI_TIERS[dir > 0 ? 'up' : 'dn'][tier]);
  return el;
}
function sectorLink(c) {
  return h('a', { class: 'oi-sector-link', href: '#', title: c.label, onclick: e => { e.preventDefault(); tip.hide(); goSector(c.key); } }, 'Open sector ↗');
}
function spineBody(o) {
  const cols = o.cols;
  const head = h('div', {class: 'oi-spine-row oi-spine-head'},
    h('span', {text:'SECTOR / BREADTH'}), h('span',{class:'oi-short-label',text:'← SHORT'}),
    h('span',{class:'oi-long-label',text:'LONG →'}), h('span',{class:'oi-peak-label',text:'PEAK'}));
  const list = h('div', {class:'oi-spine-list'}, head);
  const chip = (x, dir) => {
    const el = tint(o.chip(x, dir), dir, scoreTier(x.score));
    el.classList.add('oi-slab');
    // Linear score-proportional target width, bounded by the available lane.
    el.style.setProperty('--slab-width', (64 + 0.64 * x.score).toFixed(1) + 'px');
    return el;
  };
  for (const c of cols) {
    const all = [...c.up, ...c.dn].sort((a,b) => b.score-a.score || String(a.symbol).localeCompare(String(b.symbol)));
    const peak = all[0];
    const details = h('details',{class:'oi-spine-sector'});
    details.open = oiUi.expanded.has(c.key);
    const toggle = () => {
      details.open = !details.open;
      if (details.open) oiUi.expanded.add(c.key); else oiUi.expanded.delete(c.key);
    };
    const btn = h('button',{type:'button',class:'oi-sector-id','aria-expanded':String(details.open),title:c.label,
      onclick: toggle},
      h('strong',{text:c.code}), h('small',{text:c.label}), h('span',{class:'oi-sector-count'}, 
        h('b',{class:'oi-short-label',text:String(c.dn.length)}), ' / ', h('b',{class:'oi-long-label',text:String(c.up.length)})));
    details.addEventListener('toggle', () => btn.setAttribute('aria-expanded',String(details.open)));
    const wing = (items, dir) => h('div',{class:'oi-wing '+(dir>0?'oi-wing-up':'oi-wing-down')},
      ...items.slice(0,2).map(x=>chip(x,dir)),
      items.length>1?h('button',{type:'button',class:'oi-more'+(items.length===2?' oi-more-mobile':''),
        title:'Show all '+items.length+' names',onclick:toggle},
        h('span',{class:'oi-more-wide',text:'+'+(items.length-2)}),
        h('span',{class:'oi-more-narrow',text:'+'+(items.length-1)})):null,
      !items.length?h('span',{class:'oi-quiet',text:'·'}):null);
    // The row is outside <details>: stock links never toggle the drawer.
    const row = h('div',{class:'oi-spine-row'},btn,wing(c.dn,-1),wing(c.up,1),
      peak?h('div',{class:'oi-peak',title:peak.symbol+' · '+peak.score+'/100'},
        h('strong',{text:Math.round(peak.score)}),h('small',{text:peak.symbol})):h('span',{class:'oi-peak',text:'—'}));
    const drawer = h('div',{class:'oi-drawer'},
      h('div',{class:'oi-drawer-head'}, h('strong',{text:c.label}),sectorLink(c)),
      ...[[-1,c.dn],[1,c.up]].map(([dir,items])=>h('div',{class:'oi-drawer-side'},
        h('strong',{class:dir>0?'oi-long-label':'oi-short-label',text:(dir>0?'LONG':'SHORT')+' · '+items.length}),
        h('div',{class:'oi-drawer-tickers'},...items.map(x=>chip(x,dir)),!items.length?h('span',{text:'No qualifying names'}):null))));
    // A hidden native summary keeps details semantics; the visible row button controls it.
    details.append(h('summary',{class:'oi-native-summary',text:'Details for '+c.label}),drawer);
    list.append(row,details);
  }
  return list;
}
function polar(r, deg) {
  const a=(deg-90)*Math.PI/180;
  return [280+r*Math.cos(a),280+r*Math.sin(a)];
}
function arcBrick(r1,r2,a,b) {
  const p=polar(r2,a),q=polar(r2,b),u=polar(r1,b),v=polar(r1,a),large=b-a>180?1:0;
  return ['M',...p,'A',r2,r2,0,large,1,...q,'L',...u,'A',r1,r1,0,large,0,...v,'Z'].join(' ');
}
// A common radial pitch for every sector on each side. No per-sector rescaling
// or clamped/overlapping radii; radius encodes count, colour encodes frequency.
function radialLayout(cols) {
  const maxUp=Math.max(1,...cols.map(c=>c.up.length)), maxDn=Math.max(1,...cols.map(c=>c.dn.length));
  return {zero:143,outer:225,inner:79,up:Math.min(11,79/maxUp),dn:Math.min(11,61/maxDn)};
}
function compassBody(o) {
  const cols=o.cols, nu=signalCount(cols,'up'), nd=signalCount(cols,'dn');
  const svg=s('svg',{class:'oi-compass-svg',viewBox:'0 0 560 560',role:'group','aria-label':'Unusual OI compass, sector positions fixed; additions outside, reductions inside'});
  const {zero,outer,inner,up,dn}=radialLayout(cols);
  const step=360/Math.max(1,cols.length), gap=Math.min(1.2,step*.09);
  for(const r of [inner,111,zero,183,outer]) s('circle',{cx:280,cy:280,r,class:r===zero?'oi-ring-zero':'oi-ring-grid'},svg);
  const hud=s('g',{class:'oi-hud','pointer-events':'none'},svg);
  s('circle',{cx:280,cy:280,r:73,class:'oi-hud-disc'},hud);
  const hudTitle=s('text',{x:280,y:253,class:'oi-hud-label','text-anchor':'middle'},hud);
  const hudValue=s('text',{x:280,y:282,class:'oi-hud-value','text-anchor':'middle'},hud);
  const hudSub=s('text',{x:280,y:300,class:'oi-hud-label','text-anchor':'middle'},hud);
  const hudExtra=s('text',{x:280,y:315,class:'oi-hud-small','text-anchor':'middle'},hud);
  const showMarket=()=>{
    hudTitle.textContent='QUALIFYING NAMES';
    hudValue.textContent='+'+nu+' / −'+nd;
    hudSub.textContent=nu+nd?Math.round(100*nu/(nu+nd))+'% ADDITIONS':'NO SIGNALS';
    hudExtra.textContent='OI EVENTS · NOT PRICE';
  };
  const showSignal=(q,dir)=>{
    hudTitle.textContent=dir>0?'OI ADDITION':'OI REDUCTION';
    hudValue.textContent=q.sym;
    hudValue.setAttribute('font-size',q.sym.length>10?'12':'16');
    hudSub.textContent=(isNum(q.k)?q.k:'—')+' EVENTS TODAY';
    hudExtra.textContent=isNum(q.x)?(q.x/100).toFixed(1)+'× USUAL IN WINDOW':'WINDOW READING N/A';
  };
  function resetHUD(){hudValue.removeAttribute('font-size');showMarket();}
  showMarket();
  const select=h('select',{class:'oi-select','aria-label':'Inspect unusual OI sector'},
    h('option',{value:'',text:'All sectors · top window readings'}),
    ...cols.map(c=>h('option',{value:c.key,text:c.label+'  +'+c.up.length+' / −'+c.dn.length})));
  const ledger=h('div',{class:'oi-ledger','aria-live':'polite'});
  const marks=new Map(), labels=new Map(), rows=new Map();
  const signals=cols.flatMap(c=>[...c.up.map(q=>({q,dir:1,c})),...c.dn.map(q=>({q,dir:-1,c}))]);
  const compare=(a,b)=>(b.q.x??-Infinity)-(a.q.x??-Infinity)||a.q.sym.localeCompare(b.q.sym)||b.dir-a.dir;
  const keyOf=(q,dir)=>q.sym+'|'+dir;
  const markActive=(q,dir,on)=>marks.get(keyOf(q,dir))?.classList.toggle('oi-active',on);
  const inspect=(key)=>{
    oiUi.sector=key;
    select.value=key;
    rows.clear();
    const c=cols.find(x=>x.key===key);
    for(const [k,l] of labels)l.classList.toggle('oi-selected',!!c&&k===c.key);
    const data=signals.filter(x=>!c||x.c.key===c.key).sort(compare);
    const visible=c?data:data.slice(0,8);
    ledger.replaceChildren(h('div',{class:'oi-ledger-head'},h('strong',{text:c?c.label:'Top window readings'}),
      c?sectorLink(c):h('span',{text:data.length+' signals · select sector for all'})),
      ...visible.map(({q,dir,c:sector})=>{
        const chip=tint(o.chip(q,dir),dir,frequencyTier(q.k));
        chip.addEventListener('pointerenter',()=>{showSignal(q,dir);markActive(q,dir,true);});
        chip.addEventListener('pointerleave',()=>{resetHUD();markActive(q,dir,false);});
        chip.addEventListener('focus',()=>{showSignal(q,dir);markActive(q,dir,true);});
        chip.addEventListener('blur',()=>{resetHUD();markActive(q,dir,false);});
        const row=h('div',{class:'oi-ledger-row'},chip,h('span',{text:sector.code}),h('span',{text:isNum(q.x)?(q.x/100).toFixed(1)+'×':'—',title:'Selected-window OI reading / own average'}));
        rows.set(keyOf(q,dir),row);
        return row;
      }),!visible.length?h('p',{class:'osc-empty',text:'No qualifying signals in this selection.'}):null);
  };
  select.addEventListener('change',()=>inspect(select.value));
  for(const [i,c] of cols.entries()){
    const a=i*step,b=a+step,mid=(a+b)/2;
    const p=polar(inner,a),q=polar(outer,a);
    s('line',{x1:p[0],y1:p[1],x2:q[0],y2:q[1],class:'oi-radial-line'},svg);
    for(const [dir,items,pitch] of [[1,c.up,up],[-1,c.dn,dn]]){
      items.forEach((q,j)=>{
        const edge=zero+dir*(2+j*pitch), thickness=pitch*.82;
        const r1=dir>0?edge:edge-thickness,r2=dir>0?edge+thickness:edge;
        const mark=s('path',{d:arcBrick(r1,r2,a+gap,b-gap),class:'oi-arc',
          tabindex:0,role:'button','aria-label':q.sym+' '+(dir>0?'addition':'reduction')+', '+(q.k??'unknown')+' events today; open stock',
          onclick:()=>{tip.hide();openStock(q.sym);},
          onkeydown:e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();tip.hide();openStock(q.sym);}}},svg);
        tint(mark,dir,frequencyTier(q.k));
        mark.style.setProperty('--oi-arc-stroke',Math.min(.65,pitch*.16)+'px');
        s('title',{text:q.sym+' · '+(q.k??'—')+' events today · '+(isNum(q.x)?(q.x/100).toFixed(1)+'× usual':'window reading n/a')},mark);
        const enter=()=>{showSignal(q,dir);rows.get(keyOf(q,dir))?.classList.add('oi-active-row');};
        const leave=()=>{resetHUD();rows.get(keyOf(q,dir))?.classList.remove('oi-active-row');};
        mark.addEventListener('pointerenter',enter);
        mark.addEventListener('pointerleave',leave);
        mark.addEventListener('focus',enter);
        mark.addEventListener('blur',leave);
        marks.set(keyOf(q,dir),mark);
      });
    }
    const pos=polar(250,mid), label=s('g',{class:'oi-compass-label',transform:'translate('+pos.join(' ')+')',
      tabindex:0,role:'button','aria-label':c.label+', '+c.up.length+' added, '+c.dn.length+' reduced; inspect sector',
      onclick:()=>inspect(c.key),onkeydown:e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();inspect(c.key);}}},svg);
    s('rect',{x:-19,y:-10,width:38,height:23,rx:2,class:'oi-label-target'},label);
    s('text',{x:0,y:0,'text-anchor':'middle',class:'oi-sector-code',text:c.code},label);
    s('text',{x:0,y:10,'text-anchor':'middle',class:'oi-sector-stat',text:'+'+c.up.length+'/−'+c.dn.length},label);
    s('title',{text:c.label},label);
    labels.set(c.key,label);
  }
  // Keep the HUD above the sector hairlines.
  svg.append(hud);
  inspect(cols.some(c=>c.key===oiUi.sector)?oiUi.sector:'');
  const legend=h('div',{class:'oi-compass-legend'},
    h('span',{text:'EVENTS TODAY'}), ...[0,1,2,3].map((tier)=>h('span',{class:'oi-legend-pair'},
      h('i',{style:{background:OI_TIERS.up[tier]}}),h('i',{style:{background:OI_TIERS.dn[tier]}}),['0–4','5–9','10–14','15+'][tier])),
    h('span',{text:'Grey = unavailable'}));
  return h('div',{class:'oi-compass-body'},svg,legend,select,ledger);
}
function oscCard(o) {
  const nu=signalCount(o.cols,'up'),nd=signalCount(o.cols,'dn'),act=o.cols.filter(c=>c.up.length||c.dn.length).length;
  const steady=o.cls==='sd';
  const title=h('div',{class:'oi-instrument-head'},
    h('div',{class:'oi-instrument-id'},h('span',{class:'oi-overline',text:steady?'01 / PERSISTENCE':'02 / ANOMALY'}),
      h('h3',{text:o.title}),h('span',{class:'oi-clock',title:o.whenTitle,text:o.when})),
    o.ready?h('div',{class:'oi-summary'},h('div',{class:'oi-summary-pair'},
      h('strong',{class:'oi-long-label',text:nu}),h('small',{text:steady?'LONG':'ADDED'}),
      h('strong',{class:'oi-short-label',text:nd}),h('small',{text:steady?'SHORT':'REDUCED'})),
      h('span',{text:act+' / '+o.cols.length+' sectors'})):null);
  const card=h('section',{class:'oi-instrument '+(steady?'oi-spine':'oi-compass'),'aria-label':o.title},title,o.warn||null);
  if(!o.ready||!nu&&!nd)card.append(h('p',{class:'osc-empty oi-state',text:o.empty}));
  if(o.ready&&o.cols.length)card.append(steady?spineBody(o):compassBody(o));
  if(steady&&o.ready)card.append(h('div',{class:'oi-spine-footer',text:'Width & shade = steady score /100 · badge = above-average addition candles · select sector to expand'}));
  return card;
}

function unusualBySector(a, later) {
  const d = D(), sc = d.scans[a], many = isMulti(), thr = cfg().oi_event_above ?? 100;
  const groups = {};
  for (const m of present(a)) {
    for (const kind of ['add', 'red']) {
      if (!((evCount(m, kind, a) ?? 0) > 0)) continue;
      const g = (groups[m.sector] = groups[m.sector] || { up: [], dn: [] });
      (kind === 'add' ? g.up : g.dn).push({ sym: m.sym, x: evRead(m, kind, a), k: RD().stockBy[m.sym]?.d[kind === 'add' ? 'add_k' : 'red_k']?.[realOf(a)] ?? null });
    }
  }
  // inside a column the largest reading sits next to the strip; the sectors themselves never move
  for (const g of Object.values(groups)) for (const l of [g.up, g.dn]) l.sort((p, q) => (q.x ?? 0) - (p.x ?? 0) || p.sym.localeCompare(q.sym));
  return oscCard({
    cls: 'un', later, ready: true, cols: oscColumns(groups),
    title: 'Unusual OI compass', when: windowLabel(), whenTitle: `${many ? 'The picked candles' : 'The selected candle'}: OI added (or reduced) % above ${thr}, each stock against its own average`,
    upKey: 'oiadd', dnKey: 'oired', upHue: v('oiadd'), dnHue: v('oired'), upLabel: 'Added', dnLabel: 'Reduced', upWord: 'added', dnWord: 'reduced',
    upLong: 'Unusual OI additions (names)', dnLong: 'Unusual OI reductions (names)',
    empty: a === 0 && !sc.candles ? 'No candle has closed yet.' : `No name had an unusual OI addition or reduction in ${many ? 'the picked candles' : 'this candle'}.`,
    chip: (q, dir) => {
      const add = dir > 0, word = add ? 'addition' : 'reduction';
      // the badge: this stock's unusual OI ${word}s so far today (add_k / red_k up to the scan in view), so a
      // point-in-time chart still tells how often the name has done it today (2 Dec 2026, Arhaan)
      const c = h('a', { class: `osc-chip ${add ? 'p' : 'm'}`, href: '#', 'aria-label': `${q.sym}: unusual OI ${word}, ${q.k ?? 'unknown'} today. Open the stock in a new tab.`, onclick: (ev) => { ev.preventDefault(); tip.hide(); openStock(q.sym); } },
        h('span', { class: 'osc-sym', text: q.sym }), isNum(q.k) ? h('b', { class: 'osc-k', title: `${q.k} unusual OI ${word}${q.k === 1 ? '' : 's'} today`, text: String(q.k) }) : null);
      hover(c, () => [q.sym, [
        { label: add ? 'OI added %' : 'OI reduced %', value: isNum(q.x) ? `${Math.round(q.x)} · ${(q.x / 100).toFixed(1)}× its average` : 'n/a', color: v(add ? 'oiadd' : 'oired') },
        { label: `Unusual ${word}s today (badge)`, value: String(q.k ?? '–') },
        { label: 'Sector', value: d.stockBy[q.sym]?.sector || '–' },
      ], 'Click to open the stock in a new tab.']);
      return c;
    },
  });
}

function steadyBySector(later) {
  const MIN = cfg().pulse_steady_min_score ?? 80;
  const R = liveRun(), live = R.live, d = D();
  const day = String(state.dayKey || '').split('|')[1] || '';
  const other = live && live.as_of && day && live.as_of !== day;
  const runTxt = live ? `${live.scan_time} run${other ? ` of ${live.as_of}` : ''}` : '';
  const list = (live && live.steady ? live.steady : []).filter((x) => x.strong && isNum(x.score) && x.score >= MIN);
  const groups = {};
  for (const x of list) {
    // the strategy names a stock by its NSE and TradingView symbols; its sector is the one in the day's scan
    const m = d.stockBy[x.tv_symbol] || d.stockBy[x.symbol];
    const sec = m ? m.sector : 'Unmapped';
    const g = (groups[sec] = groups[sec] || { up: [], dn: [] });
    (x.side === 'short' ? g.dn : g.up).push(x);
  }
  for (const g of Object.values(groups)) for (const l of [g.up, g.dn]) l.sort((p, q) => q.score - p.score || String(p.symbol).localeCompare(String(q.symbol)));
  const empty = !R.ready ? (R.error ? `Could not load the strategy run: ${R.error}` : 'Loading the strategy run…')
    : !live ? 'Steady OI needs Zerodha intraday candles.'
      : `No name scores ${MIN} or more on the ${runTxt}.`;
  return oscCard({
    cls: 'sd', later, ready: R.ready && !!live, cols: oscColumns(groups),
    title: 'Steady OI build-up', when: live ? `Score ${MIN}+ · ${runTxt}` : `Score ${MIN}+`,
    whenTitle: 'Strong steady OI build-up from the newest Short-term strategy run. It covers the whole day and does not follow the time window.',
    upLabel: 'Build-up', upHue: 'linear-gradient(180deg, var(--violet), var(--k-ind))', upLong: `Steady OI build-up, score ${MIN}+`, empty,
    warn: live && live.roll_window ? h('p', { class: 'oin-warn', text: 'Rollover session: TradingView shows next-month OI additions before the near-month unwinding, so steady build-up is not trusted today.' }) : null,
    chip: (x) => {
      const long = x.side === 'long', word = long ? 'long' : 'short';
      const c = h('a', { class: 'osc-chip nt', href: '#', 'aria-label': `${x.symbol}: steady ${word} build-up, ${x.added_candles ?? 'unknown'} above-average OI candles today, score ${Math.round(x.score)}. Open the stock in a new tab.`, onclick: (ev) => { ev.preventDefault(); tip.hide(); openStock(x.tv_symbol || x.symbol); } },
        // the badge: candles today with OI added above the stock's own average (2 Dec 2026, Arhaan)
        h('span', { class: 'osc-sym', text: x.symbol }), isNum(x.added_candles) ? h('b', { class: 'osc-k', title: `${x.added_candles} above-average OI candles today`, text: String(x.added_candles) }) : null);
      hover(c, () => [`${x.symbol} · steady ${word} build-up`, [
        { label: 'Above-average OI candles today', value: `${x.added_candles ?? '–'} of ${x.usable_candles ?? '–'}` },
        { label: 'Steady score', value: `${Math.round(x.score)} of 100` },
        { label: 'Side', value: long ? 'Long-side price direction' : 'Short-side price direction' },
        { label: 'OV against its usual', value: isNum(x.ov_vs_usual) ? `${x.ov_vs_usual.toFixed(2)}×` : '–' },
        { label: 'Net OI (average candles)', value: isNum(x.net_units) ? x.net_units.toFixed(1) : '–' },
        { label: 'Price condition met', value: x.price_ok ? 'yes' : 'no' },
      ], `From the ${runTxt}. Click to open the stock in a new tab.`]);
      return c;
    },
  });
}

/** Top five sectors up and top five down, in the Sector scorecard's own order: breadth (the share of names up),
 * then the median price %. Up = more names up than down; Down = the mirror. Thin and unmapped groups are left out,
 * as they are from the scorecard's main list. */
function sectorMovers(a) {
  const d = D(), rows = sectorRows(a);
  const all = rows.filter((r) => !r.thin && !r.unmapped && r.x.n);
  const ups = sortSectors(all, 'breadth', -1).filter((r) => r.x.up > r.x.down);
  const downs = sortSectors(all, 'breadth', 1).filter((r) => r.x.down > r.x.up);
  const shown = [ups.slice(0, 5), downs.slice(0, 5)];
  const time = d.scans[a].label;
  const panel = (dir, list, total) => {
    const up = dir > 0, word = up ? 'up' : 'down';
    const body = list.length
      ? h('ol', { class: 'mv-list' }, h('li', { class: 'mv-hd v3', 'aria-hidden': 'true' }, h('span'), h('span', { text: 'Sector' }), h('span', { text: 'Breadth' }), h('span', { text: 'Median' }), h('span', { text: 'OI rising' })), ...list.map((r, i) => {
        const x = r.x, pu = x.n ? (100 * x.up) / x.n : 0, pd = x.n ? (100 * x.down) / x.n : 0;
        const ou = x.oi_up ?? null, on = x.oi_n ?? 0;
        const li = h('li', {}, h('a', {
          class: 'mv-row v3', href: '#', 'aria-label': `${i + 1}. ${r.label}: ${Math.round(pu)}% of names up (${x.up} up, ${x.down} down), median ${fmtPx(x.med)}, ${ou ?? '–'} of ${on} with OI rising. Open the sector.`,
          onclick: (ev) => { ev.preventDefault(); goSector(r.key); },
        },
        h('span', { class: 'mv-rk', text: String(i + 1) }),
        h('span', { class: 'mv-name', text: r.label }),
        ocChip(x.oc_med, 'sm mv-oc'),
        h('span', { class: 'mv-br' }, h('b', { text: `${Math.round(pu)}%` }), h('span', { text: `${x.up}/${x.n}` })),
        h('span', { class: 'mv-px ' + (!isNum(x.med) || x.med === 0 ? '' : x.med > 0 ? 'up' : 'down'), text: fmtPx(x.med) }),
        h('span', { class: 'mv-ov' }, h('b', { text: isNum(ou) ? `${ou}/${on}` : '–' })),
        h('span', { class: 'mv-split', 'aria-hidden': 'true' }, h('i', { class: 'u', style: { width: `${pu}%` } }), h('i', { class: 'd', style: { width: `${pd}%` } })),
        h('span', { class: 'mv-obar', 'aria-hidden': 'true' }, isNum(ou) && on ? h('i', { style: { width: `${Math.max(3, (100 * ou) / on)}%` } }) : null)));
        const lead = (up ? x.top_up : x.top_down) || [];
        hover(li, () => [r.label, [
          { label: 'Names up · down', value: `${x.up} · ${x.down}${x.flat ? ` · ${x.flat} flat` : ''} (${Math.round(pu)}% up)`, color: v(word) },
          { label: 'Median price %', value: fmtPx(x.med) },
          { label: 'Median open → close', value: fmtPx(x.oc_med) },
          { label: 'OI rising since yesterday', value: `${x.oi_up ?? '–'} of ${x.oi_n ?? '–'} · median OI ${fmtSigned(x.oi_med, 2, '%')}`, color: v('oiadd') },
          ...lead.map(([sym, p], j) => ({ label: `${j ? 'Next' : 'Top'} mover · ${sym}`, value: `${fmtPx(p)} · O→C ${fmtPx(ocPct(D().stockBy[sym], A()))}` })),
        ], 'Click to open this sector.']);
        return li;
      }))
      : h('p', { class: 'mv-empty', text: `No sector has more names ${word} than ${up ? 'down' : 'up'} at ${time}.` });
    if (list.length && list.length < 5) body.append(h('li', { class: 'mv-more', text: `Only ${list.length} sector${list.length === 1 ? ' has' : 's have'} more names ${word} than ${up ? 'down' : 'up'}.` }));
    return h('section', { class: `card mv ${word}`, 'aria-label': `Top sectors ${word}` },
      h('div', { class: 'mv-h' },
        h('span', { class: 'mv-ic', 'aria-hidden': 'true', text: up ? '▲' : '▼' }),
        h('div', { class: 'mv-t' }, h('h2', { text: `Top 5 sectors ${word}` }), h('p', { text: up ? 'Most names up first' : 'Most names down first' })),
        h('span', { class: 'mv-n', title: `${total} of the ${all.length} sectors have more names ${word} than ${up ? 'down' : 'up'}` }, h('b', { text: String(total) }), ` of ${all.length} ${word}`)),
      body);
  };
  return h('div', { class: 'movers' },
    panel(1, shown[0], ups.length), panel(-1, shown[1], downs.length),
    h('p', { class: 'mv-f' }, 'Ranked as the Sector scorecard ranks them: by breadth (the share of names up), then the median price %. ',
      h('a', { href: '#sectors', onclick: (ev) => { ev.preventDefault(); go('sectors'); } }, 'Sector scorecard')));
}

function vitalsHow() {
  return h('button', { type: 'button', class: 'linkbtn', 'aria-expanded': String(state.howOpen), onclick: () => { state.howOpen = !state.howOpen; hooks.render(); } }, icon(ICON.info), 'How these are read');
}
/** ROI: how many stocks had an unusual OI addition in the candle(s) in view, against the median candle of the day
 * so far. 100 = a typical candle today, 150 = half as many again. The yardstick (the median candle) is always read
 * from the stored day up to the scan in view, so a single picked candle in Snapshot still reads against its day
 * and not against itself. */
function roiNow(a) {
  const R = RD(), MR = R.groups.market[state.scope] || R.groups.market.all;
  const cnt = [...Array(RA() + 1).keys()].map((t) => st(MR, t).add_new).filter(isNum);
  // several candles picked: the average per picked candle, so it still reads against one typical candle
  const sum = gNow(mkt(), a).add_new, now = isMulti() && isNum(sum) ? Math.round((10 * sum) / D().T) / 10 : st(mkt(), a).add_new;
  if (!cnt.length || !isNum(now)) return { v: null, now: null, med: null };
  const s = [...cnt].sort((p, q) => p - q), mid = s.length >> 1, med = s.length % 2 ? s[mid] : (s[mid - 1] + s[mid]) / 2;
  return { v: med > 0 ? Math.round((100 * now) / med) : null, now, med };
}
/** The day the vital-sign lines are drawn on: the stored day from the open to the scan in view. In Snapshot the
 * picked scans are drawn in colour over the rest of the day in grey, so a single picked candle still shows where
 * it sits in its day. Figures above the lines always follow the window. */
function lineDay() {
  const R = RD(), end = RA(), p = winPicks();
  return { R, M: R.groups.market[state.scope] || R.groups.market.all, ts: [...Array(end + 1).keys()], picks: p ? new Set(p) : null,
    open: R.open, tf: R.tf, close: Math.min(R.close, Math.max((R.xs[end] ?? R.close) + R.tf, R.open + 60)) };
}
/** Vital signs as a strip of four cards (Direction, Momentum, Location, Participation), each built the same way: name and status, three figures, the day's line. */
function vitalsStrip(a, later) {
  const M = mkt(), x = gNow(M, a), vs = vitals(a), thr = cfg().rvol_active;
  const run = intervalStreak(M, a), roi = roiNow(a);
  const L = lineDay(), S = (t) => st(L.M, t), many = isMulti();
  const num = (q) => (isNum(q) ? String(q) : '–');
  // a figure with a filter key (links.js VF) is a button: it opens Stocks in a new tab with exactly the names it counts
  const fig = (val0, lab, tone, title, vf) => {
    const go1 = vf && vfOk(vf) && isNum(vfCount(vf));
    if (!go1) return h('div', { class: 'vc' + (tone ? ' ' + tone : ''), title: vf && !vfOk(vf) ? `${title ? title + ' · ' : ''}With several candles picked this adds up the candles, so it does not name stocks.` : title || null }, h('b', { text: val0 }), h('span', { text: lab }));
    const n = vfCount(vf);
    return h('button', { type: 'button', class: 'vc vlk' + (tone ? ' ' + tone : ''), title: `${title ? title + ' · ' : ''}Open ${n === 1 ? 'this stock' : `these ${n} stocks`} in a new tab`,
      'aria-label': `${val0} ${lab}: open ${n === 1 ? 'this stock' : `these ${n} stocks`} on Stocks in a new tab`, onclick: (ev) => { ev.stopPropagation(); tip.hide(); openVital(vf); } },
    h('b', { text: val0 }), h('span', { text: lab }));
  };
  // steady OI build-up: the same rule as the Steady OI by sector chart (strong, score at or above pulse_steady_min_score,
  // newest Short-term run); it covers the whole day and does not follow the time window
  const steady = () => {
    const MIN = cfg().pulse_steady_min_score ?? 80, R = liveRun(), live = R.live;
    const n = live && live.steady ? live.steady.filter((q) => q.strong && isNum(q.score) && q.score >= MIN).length : null;
    const title = !R.ready ? 'Loading the strategy run…' : !live ? 'Steady OI needs Zerodha intraday candles.'
      : `Stocks with a strong steady OI build-up (score ${MIN}+) on the ${live.scan_time} Short-term run. Covers the whole day; does not follow the time window.`;
    return fig(num(n), 'Steady OI', '', title);
  };
  const figs = {
    dir: [fig(num(x.up), 'Up', 'up', 'Names up on the day', 'up'), fig(num(x.down), 'Down', 'dn', 'Names down on the day', 'down'), fig(x.ad != null ? x.ad.toFixed(2) : '–', 'A/D ratio', '', 'Names up ÷ names down on the day')],
    mom: x.i_n ? [fig(num(x.i_up), 'Rose', 'up', `Names that rose in ${many ? 'the picked candles' : 'the last candle'}`, 'rose'), fig(num(x.i_down), 'Fell', 'dn', `Names that fell in ${many ? 'the picked candles' : 'the last candle'}`, 'fell'), fig(run ? `${Math.abs(run)}${run > 0 ? '▲' : '▼'}` : '–', 'In a row', run > 0 ? 'up' : run < 0 ? 'dn' : '', 'Candles in a row with more names rising (▲) or falling (▼)')]
      : [fig('–', 'Rose'), fig('–', 'Fell'), fig('–', 'In a row')],
    // Participation (8 Dec 2026, Arhaan): the old Participation and Positioning cards in one; median RVOL left the
    // figures (it stays on the line), so median OI is shown once
    par: [fig(fmtSigned(x.oi_med, 2, '%'), 'OI median', 'ink', 'Median net OI change since yesterday (near + next futures): the black line. Click for every name, highest net OI first', 'oimed'),
      fig(num(x.oi_up), `OI up /${x.oi_n ?? '–'}`, '', 'Stocks with net OI up since yesterday', 'oiup'),
      // unusual OI: additions and reductions each in their own block (8 Dec 2026, Arhaan)
      fig(`+${x.add_new ?? 0}`, 'Unusual +', 'up', `Unusual OI additions in ${many ? 'the picked candles' : 'this candle'}${isNum(roi.v) ? ` · ROI ${roi.v}: ${roi.now} additions against ${fmt(roi.med, roi.med % 1 ? 1 : 0)} in the median candle today (100 = typical)` : ''}`, 'add'),
      fig(`−${x.red_new ?? 0}`, 'Unusual −', 'dn', `Unusual OI reductions in ${many ? 'the picked candles' : 'this candle'}`, 'red'),
      steady()],
  };
  const scanName = (t) => { const sc = L.R.scans[t]; return `${sc.range || sc.label} candle${L.picks && !L.picks.has(t) ? ' · not picked' : ''}`; };
  const base = { height: 70, ts: L.ts, xs: L.ts.map((t) => L.R.xs[t]), open: L.open, close: L.close, tf: L.tf, picks: L.picks, onPick: L.picks ? null : (t) => hooks.setAsof(t) };
  const note = L.picks ? null : 'Click to view this scan.';
  const opts = {
    dir: { ...base, kind: 'share', values: L.ts.map((t) => (S(t).n ? (100 * S(t).up) / S(t).n : null)), domain: [0, 100], label: 'Share of names up through the day',
      tip: (t) => [scanName(t), [{ color: v('up'), label: 'Names up', value: `${S(t).up ?? '–'} · ${pcs(S(t).up, S(t).n)}` }, { color: v('down'), label: 'Names down', value: `${S(t).down ?? '–'}` }, { label: 'A/D ratio', value: S(t).ad != null ? S(t).ad.toFixed(2) : '–' }], note] },
    mom: { ...base, kind: 'cols', cols: L.ts.map((t) => (S(t).i_n ? [S(t).i_up, S(t).i_down] : null)), label: 'Last-candle breadth through the day: names that rose above the line, fell below it',
      tip: (t) => [scanName(t), S(t).i_n ? [{ color: v('up'), label: 'Rose in the candle', value: String(S(t).i_up) }, { color: v('down'), label: 'Fell in the candle', value: String(S(t).i_down) }] : [{ label: 'Last candle', value: 'first scan: nothing to compare' }], note] },
    par: { ...base, kind: 'dual',
      // the rich crosshair (8 Dec 2026, Arhaan): time capsule + three readings, RVOL with its change since the previous scan
      read: (t, i) => {
        const sc = L.R.scans[t], q = S(t), p0 = i > 0 ? S(L.ts[i - 1]).rvol_med : null, rv = q.rvol_med;
        const d = isNum(rv) && isNum(p0) ? Math.round(rv) - Math.round(p0) : null;
        return { time: `${sc.range || sc.label}${L.picks && !L.picks.has(t) ? ' · not picked' : ''}`, rows: [
          { label: 'Unusual adds', value: `+${q.add_new ?? 0}`, tone: 'up' },
          { label: 'Unusual cuts', value: `−${q.red_new ?? 0}`, tone: 'dn' },
          { label: 'RVOL', value: isNum(rv) ? fmt(rv, 0) : '–', tone: 'rv',
            delta: d == null ? null : d === 0 ? '0' : `${d > 0 ? '▲' : '▼'}${Math.abs(d)}`, deltaTone: d > 0 ? 'up' : d < 0 ? 'dn' : '' }] };
      }, rvol: L.ts.map((t) => S(t).rvol_med ?? null), oi: L.ts.map((t) => S(t).oi_med ?? null), ref: thr, label: 'Median RVOL (violet) and median net OI % (black) through the day',
      tip: (t) => [scanName(t), [{ color: v('rvol'), label: 'Median RVOL', value: isNum(S(t).rvol_med) ? fmt(S(t).rvol_med, 0) : '–' }, { color: v('ink'), label: 'Median net OI', value: fmtSigned(S(t).oi_med, 2, '%') },
        { color: v('oiadd'), label: 'Unusual OI adds · cuts', value: `+${S(t).add_new ?? 0} · −${S(t).red_new ?? 0}` }], note] },
  };
  // RVOL > 100 (8 Dec 2026, Arhaan): a small index on the legend line, where the 'dashed: RVOL 100' note was
  const rvIdx = () => {
    const lab = `RVOL > ${thr}`, val0 = num(x.rvol_k), t0 = `Stocks busier than usual for this time of day, of ${x.rvol_n ?? '–'} · median RVOL ${isNum(x.rvol_med) ? fmt(x.rvol_med, 0) : '–'} (dashed line = ${thr})`;
    const inner = [h('span', { text: lab }), h('b', { text: val0 })];
    const n = vfOk('rvol') ? vfCount('rvol') : null;
    return isNum(n) ? h('button', { type: 'button', class: 'vt-lg-n vt-rv', 'aria-label': `${t0} · open ${n === 1 ? 'this stock' : `these ${n} stocks`} in a new tab`, onclick: (ev) => { ev.stopPropagation(); tip.hide(); openVital('rvol'); } }, ...inner)
      : h('span', { class: 'vt-lg-n vt-rv', 'aria-label': t0 }, ...inner);
  };
  const legend = { par: h('div', { class: 'vt-lg' }, legendKey(v('rvol'), 'RVOL', 'ln'), legendKey(v('ink'), 'Net OI', 'ln'), rvIdx()) };
  const strip = h('div', { class: 'vstrip v3 v4' });
  for (const r of vs) {
    const status = h('span', { class: 'vs-s', style: { background: mixc(r.hue, 13), boxShadow: `inset 0 0 0 1px ${mixc(r.hue, 30)}` } },
      h('i', { class: 'sdot', style: { background: v(r.hue) } }), r.status);
    // Location (2 Dec 2026, Arhaan): the Key changes view, shrunk: PDH, PDV, PDL and RVOL with the change since the
    // previous scan, the share bar and the previous value. The status word above it stays the Vital signs reading.
    if (r.key === 'loc') {
      const cell = h('div', { class: 'vtile card vt-loc' },
        h('div', { class: 'vt-h' }, h('span', { class: 'vs-l', text: r.label }), status),
        h('div', { class: 'kt-grid mini' }, ...keyRows(a).map((q) => ktCell(q, true))));
      hover(cell.firstChild, () => [`${r.label}: ${r.status}`, [], `${r.desc}. ${r.rule} The cells below are the Key changes for the scan in view.`]);
      strip.append(cell);
      continue;
    }
    const box = h('div', { class: 'vt-ch' });
    later.push(() => vitalChart(box, opts[r.key]));
    const cell = h('div', { class: 'vtile card vt-' + r.key },
      h('div', { class: 'vt-h' }, h('span', { class: 'vs-l', text: r.label }), status),
      h('div', { class: 'vcells' + (figs[r.key].length > 3 ? ' c' + figs[r.key].length : '') }, ...figs[r.key]),
      box, legend[r.key] || null);
    // Participation has no card-wide hover (8 Dec 2026, Arhaan): its crosshair readout says it, the long text was noise
    if (r.key !== 'par') hover(cell, () => [`${r.label}: ${r.status}`, [], `${r.desc}. ${r.rule}`]);
    strip.append(cell);
  }
  return h('section', { class: 'vwrap', 'aria-label': 'Vital signs' },
    state.howOpen ? h('div', { class: 'how card' }, ...vs.map((r) => h('div', {}, h('b', { text: r.label + ': ' }), r.rule)),
      h('div', {}, h('b', { text: 'Steady OI: ' }), `stocks with a strong steady OI build-up (score ${cfg().pulse_steady_min_score ?? 80}+) on the newest Short-term run, as in Steady OI by sector; it covers the whole day.`),
      h('div', {}, h('b', { text: 'Participation line: ' }), `median RVOL (violet, dashed at ${thr} = usual volume) and median net OI % since yesterday (black), each on its own scale.`),
      h('div', {}, h('b', { text: 'ROI (hover Unusual + in Participation): ' }), 'stocks with an unusual OI addition in the candle in view, against the median candle of the day so far. 100 = a typical candle today.'),
      h('div', {}, h('b', { text: 'Snapshot: ' }), 'the figures use the picked candles only; the lines show the day to the scan in view in grey, with the picked scans in colour.'),
      h('div', { class: 'muted', text: 'Every threshold lives under "vitals" in reference/config.json.' })) : null,
    strip);
}

// ---------------------------------------------------------------- what changed: the main readout of the selected candle
/** Distinct stocks with an unusual OI addition (or reduction) in candle t, and how many had a valid reading.
 * The same rule as the Unusual OI cards and the All stocks 'this candle' filters: add_new / red_new above 0. */
function oiCount(t, kind) {
  if (t < 0) return { k: null, n: null };
  const names = present(t), key = kind === 'add' ? 'oi_added_pct' : 'oi_reduced_pct', nk = kind === 'add' ? 'add_new' : 'red_new';
  return { k: names.filter((m) => m.d[nk][t] > 0).length, n: names.filter((m) => isNum(val(m, key, t))).length };
}
/** The four Key changes rows (PDH, PDV, PDL, RVOL) of scan a against the stored scan before it, shown in the
 * Location tile of Vital signs (2 Dec 2026, Arhaan; the separate Key changes card was removed the same day). */
function keyRows(a) {
  const d = D(), M = mkt(), x = st(M, a), sc = d.scans[a];
  // the previous scan is the stored one before this candle, whether or not it is in the window
  const p = sc.i > 0 ? st(M._real || M, sc.i - 1) : null;
  return [
    { vf: 'pdh', ac: 'PDH', label: 'ABOVE', sub: 'Closed above the previous day’s high', k: x.pdh_k, n: x.pdh_n, pk: p?.pdh_k, pn: p?.pdh_n, hue: 'up', good: 1 },
    { vf: 'pdv', ac: 'PDV', label: 'ABOVE', sub: 'Closed above the previous day’s VWAP', k: x.vwap_k, n: x.vwap_n, pk: p?.vwap_k, pn: p?.vwap_n, hue: 'up', soft: true, good: 1 },
    { vf: 'pdl', ac: 'PDL', label: 'BELOW', sub: 'Closed at or below the previous day’s low', k: x.pdl_k, n: x.pdl_n, pk: p?.pdl_k, pn: p?.pdl_n, hue: 'down', good: -1 },
    { vf: 'rvol', ac: 'RVOL', label: `ABOVE ${cfg().rvol_active}`, sub: 'Busier than usual for this time of day', k: x.rvol_k, n: x.rvol_n, pk: p?.rvol_k, pn: p?.rvol_n, hue: 'rvol', good: 0 },
  ];
}
/** One Key changes cell: name, change since the previous scan, count of valid readings, share bar, previous value. */
function ktCell(r, mini = false) {
  const sh = isNum(r.k) && r.n ? r.k / r.n : null, psh = isNum(r.pk) && r.pn ? r.pk / r.pn : null;
  // suppress a change when the valid readings moved by more than a tenth: the counts are not comparable
  const comparable = isNum(r.n) && isNum(r.pn) && r.pn > 0 && Math.abs(r.n - r.pn) / r.pn <= 0.1;
  const dlt = isNum(r.k) && isNum(r.pk) && comparable ? r.k - r.pk : null;
  const tone = dlt == null || dlt === 0 ? '' : r.good === 0 ? (r.hue === 'rvol' ? 'rv' : r.hue) : dlt * r.good > 0 ? 'up' : 'down';
  const col = r.soft ? mixc(r.hue, 55) : v(r.hue);
  const dTxt = dlt == null ? (isNum(r.k) && isNum(r.pk) && !comparable ? 'n/c' : '–') : dlt === 0 ? '0' : (dlt > 0 ? '+' : '−') + Math.abs(dlt);
  const bar = h('div', { class: 'rd-bar', role: 'img', 'aria-label': sh == null ? 'no valid readings' : `${pcs(r.k, r.n)} of valid readings${psh != null ? `, was ${pcs(r.pk, r.pn)}` : ''}` },
    sh != null ? h('i', { class: 'f', style: { width: `${(100 * sh).toFixed(1)}%`, background: col } }) : null,
    psh != null ? h('i', { class: 'pm', style: { left: `${(100 * psh).toFixed(1)}%` }, title: `Previous: ${pcs(r.pk, r.pn)}` }) : null);
  return h('div', { class: 'kt' + (mini ? ' mini' : ''), style: { '--c': col }, title: r.sub },
    h('div', { class: 'kt-h' },
      h('span', { class: 'pdt' }, h('span', { class: 'pdt-a' }, h('i', { class: 'sq', style: { background: col } }), h('b', { text: r.ac })), h('span', { class: 'pdt-s', text: r.label })),
      h('span', { class: 'kt-d ' + tone, title: dlt == null && isNum(r.k) && isNum(r.pk) && !comparable ? 'Not shown: the number of valid readings changed by more than a tenth' : 'Change since the previous scan', text: dTxt })),
    h('div', { class: 'kt-n' }, isNum(r.k) && r.k > 0
      ? h('button', { type: 'button', class: 'kt-lk', title: `Open ${r.k === 1 ? 'this stock' : `these ${r.k} stocks`} in a new tab`, onclick: (ev) => { ev.stopPropagation(); tip.hide(); openVital(r.vf); } }, h('b', { text: String(r.k) }))
      : h('b', { text: isNum(r.k) ? String(r.k) : '–' }), h('span', { class: 'of', text: r.n ? `/${r.n}` : '' }), h('span', { class: 'kt-p', text: sh == null ? '' : pcs(r.k, r.n) })),
    bar,
    h('div', { class: 'kt-f', text: isNum(r.pk) ? `was ${r.pk} · ${pcs(r.pk, r.pn)}` : 'first scan' }));
}
const zoomClose = (a) => { const d = D(); return Math.min(d.close, Math.max((d.xs[a] ?? d.close) + d.tf, d.open + 60)); };
const chipFor = (sym) => h('a', { class: 'chip', href: '#', text: sym, onclick: (ev) => { ev.preventDefault(); openStock(sym); } });

// ---------------------------------------------------------------- where the breadth is
function breadthCard() {
  const a = A(), steps = cfg().breadth_square_steps || [0.5, 1, 2];
  const names = present(a), by = {};
  for (const m of names) { const p = val(m, 'price_pct', a); if (isNum(p)) (by[m.sector] = by[m.sector] || []).push({ sym: m.sym, p, oc: ocPct(m, a), loc: m.d.loc[a] }); }
  const rows = sectorRows(a).map((r) => {
    const mem = by[r.key] || [];
    return { ...r, up: mem.filter((q) => q.p > 0).sort((p, q) => p.p - q.p).map((q) => ({ ...q, beyond: q.loc === 3 })),
      down: mem.filter((q) => q.p < 0).sort((p, q) => q.p - p.p).map((q) => ({ ...q, beyond: q.loc === 0 })) };
  });
  const main = rows.filter((r) => !r.thin && !r.unmapped).sort((p, q) => (q.x.up - q.x.down) / q.x.n - (p.x.up - p.x.down) / p.x.n || (q.x.med ?? 0) - (p.x.med ?? 0));
  const tail = rows.filter((r) => r.thin || r.unmapped).sort((p, q) => (p.unmapped ? 1 : 0) - (q.unmapped ? 1 : 0) || (q.x.up - q.x.down) / q.x.n - (p.x.up - p.x.down) / p.x.n || (q.x.med ?? 0) - (p.x.med ?? 0));
  const maxD = Math.max(1, ...rows.map((r) => r.down.length)), maxU = Math.max(1, ...rows.map((r) => r.up.length));
  const center = 28 + maxD * 11 + 4, stripW = center + 4 + maxU * 11 + 30;
  const gridCols = `236px 118px ${stripW}px 44px 92px 96px 66px`;
  const head = h('div', { class: 'bt-head', style: { gridTemplateColumns: gridCols } },
    h('span', { text: 'Sector · names' }), h('span', { text: 'Score' }),
    h('span', { class: 'bt-dir', style: { width: stripW + 'px' } }, h('span', { style: { width: center - 6 + 'px' }, class: 'l', text: '◀ Down' }), h('span', { class: 'r', text: 'Up ▶' })),
    h('span', { class: 'r', text: '% up' }), h('span', { class: 'r', text: 'Median' }), h('span', { text: 'Through the day' }), h('span', { text: 'Last candle' }));
  const rowEl = (r) => {
    const x = r.x;
    const el = h('a', { class: 'hrow bt-row' + (r.thin || r.unmapped ? ' faded' : ''), href: '#', style: { gridTemplateColumns: gridCols }, onclick: (ev) => { ev.preventDefault(); goSector(r.key); } },
      h('span', { class: 'bt-name' }, codeChip(r.code), h('span', { class: 'nm', text: r.label }), h('span', { class: 'nn', text: `${x.n}${r.map_n ? '/' + r.map_n : ''}` })),
      h('span', {}, pill(x, `${r.label}: sector score${r.unmapped ? ' (not in the sector map)' : ''}`, { sm: true })),
      dotStrip({ width: stripW, center, up: r.up, down: r.down, steps, label: `${r.label}: ${x.up} up, ${x.down} down`, onPick: (sym) => openStock(sym) }),
      h('span', { class: 'r muted2', text: pcs(x.up, x.n) }),
      h('span', { class: 'r b bt-px' }, h('b', { text: fmtPx(x.med) }), ocChip(x.oc_med, 'sm')),
      h('span', {}, spark({ kind: 'zero', w: 88, h: 22, values: series(r.g, 'med'), minSpan: 0.4, label: `${r.label} median Price % through the day` })),
      h('span', { class: 'lc' }, x.i_n ? udPair(x.i_up, x.i_down, 'sm') : h('span', { class: 'muted', text: '–' })));
    return el;
  };
  const shades = [32, 54, 76, 100].map((k) => h('i', { class: 'sq', style: { background: k === 100 ? v('up') : mixc('up', k, v('surface')) } }));
  const right = h('div', { class: 'legend' }, h('span', { class: 'lk' }, ...shades, h('span', { style: { marginLeft: '4px' }, text: `${steps[0]} · ${steps[1]} · ${steps[2]}%+ move` })),
    h('span', { class: 'lk' }, h('i', { class: 'sq ring', style: { background: v('up') } }), 'beyond yesterday’s high or low'),
    h('a', { href: '#', class: 'go', onclick: (ev) => { ev.preventDefault(); go('sectors'); } }, 'Open Sectors', icon(ICON.arrowR)));
  const box = h('div', { class: 'bt-scroll' }, h('div', { class: 'bt' }, head, ...main.map(rowEl),
    tail.length ? h('div', { class: 'bt-sub', text: `Thin groups · fewer than ${cfg().thin_group_n} names · faded` }) : null, ...tail.map(rowEl)));
  return section('Where the breadth is', 'Every stock is one square: left of the line if it is down on the day, right if it is up. Sectors are ranked by net breadth; click one to open it in the sector scorecard.', right, box);
}

// ---------------------------------------------------------------- sector-by-sector OI build-up (small multiples)
/** One card per sector, in the same order as OI by sector (net unusual OI additions since the open). Each card:
 * the sector's median price % through the day (shape only), and below it the unusual OI events read in each
 * candle, additions above the zero line and reductions below, on one scale shared by every card. */
/** One card per sector: median price through the day above, its qualifying OI events below. Shown on the Sectors tab. */
export function sectorGrid(a, later, only = null) {
  const d = D(), xs = idxs(), zc = zoomClose(a);
  // only: a Set of sector keys ("Major sectors" is on): just those, largest first
  const rows = sectorRows(a).filter((r) => (only ? only.has(r.key) : !r.unmapped || (r.x.add_k ?? 0) || (r.x.red_k ?? 0)));
  const oiFirst = (p, q) => ((q.x.add_k ?? 0) - (q.x.red_k ?? 0)) - ((p.x.add_k ?? 0) - (p.x.red_k ?? 0)) || (q.x.add_k ?? 0) - (p.x.add_k ?? 0) || p.code.localeCompare(q.code);
  rows.sort(only ? (p, q) => (q.x.n || 0) - (p.x.n || 0) || oiFirst(p, q) : oiFirst);
  const max = Math.max(1, ...rows.flatMap((r) => xs.flatMap((t) => [st(r.g, t).add_new ?? 0, st(r.g, t).red_new ?? 0])));
  const membersAt = (key, t) => present(t).filter((m) => m.sector === key);
  const cards = rows.map((r) => {
    const x = r.x, med = x.med, tone = !isNum(med) || med === 0 ? '' : med > 0 ? 'up' : 'down';
    const chart = h('div', { class: 'sg-chart' });
    let cardEl = null;
    // the hover card: time, the median price, breadth and the candle's unusual OI, with up to three names a side
    const hoverNode = (t) => {
      const y = st(r.g, t), mem = membersAt(r.key, t), sc0 = d.scans[t];
      const ad = mem.filter((m) => m.d.add_new[t] > 0).map((m) => m.sym).sort(), rd = mem.filter((m) => m.d.red_new[t] > 0).map((m) => m.sym).sort();
      const pt = !isNum(y.med) || y.med === 0 ? '' : y.med > 0 ? 'up' : 'down';
      const names = (q, cls) => (q.length ? h('div', { class: 'lx-names ' + cls }, ...q.slice(0, 3).map((sym) => h('span', { text: sym })), q.length > 3 ? h('em', { text: `+${q.length - 3}` }) : null) : null);
      return h('div', { class: 'lx' },
        h('div', { class: 'lx-h' }, h('b', { text: r.code }), h('span', { class: 'lx-t', text: sc0.range })),
        h('div', { class: 'lx-big' }, h('b', { class: pt, text: fmtPx(y.med) }), h('span', { text: 'median price' }), ocChip(y.oc_med)),
        h('div', { class: 'lx-g' },
          h('div', {}, h('b', { text: isNum(y.up) && y.n ? pcs(y.up, y.n) : '–' }), h('span', { text: 'names up' })),
          h('div', { class: 'add' }, h('b', { text: y.add_new ? `+${y.add_new}` : '0' }), h('span', { text: 'OI adds' })),
          h('div', { class: 'red' }, h('b', { text: y.red_new ? `−${y.red_new}` : '0' }), h('span', { text: 'OI cuts' }))),
        names(ad, 'add'), names(rd, 'red'));
    };
    later.push(() => sectorOiChart(chart, {
      compact: true, tipSide: { anchor: () => cardEl, node: hoverNode },
      open: d.open, close: zc, tf: d.tf, xs: xsNow(), price: series(r.g, 'med'), add: series(r.g, 'add_new'), red: series(r.g, 'red_new'), max,
      label: `${r.label}: median price % through the day, and unusual OI events in each candle`,
      tip: (t) => {
        const y = st(r.g, t), mem = membersAt(r.key, t);
        const ad = mem.filter((m) => m.d.add_new[t] > 0).map((m) => m.sym).sort(), rd = mem.filter((m) => m.d.red_new[t] > 0).map((m) => m.sym).sort();
        const list = (q) => (q.length ? `${q.slice(0, 4).join(', ')}${q.length > 4 ? ` +${q.length - 4}` : ''}` : '–');
        return [`${r.code} · ${candleLabel(d.scans[t].candles)} candle`, [
          { label: 'Median price %', value: fmtPx(y.med), color: v('price') },
          { label: 'Median open → close', value: fmtPx(y.oc_med) },
          { label: `OI additions ${y.add_new ?? 0}`, value: list(ad), color: v('oiadd') },
          { label: `OI reductions ${y.red_new ?? 0}`, value: list(rd), color: v('oired') },
          { label: 'Names up', value: pcs(y.up, y.n) },
        ], 'Click the card to open this sector.'];
      },
    }));
    const breadthSpark = spark({ kind: 'line', color: v('up'), w: 72, h: 18, values: series(r.g, 'pct_up'), minSpan: 20, label: `${r.label}: share of names up through the day` });
    cardEl = h('a', { class: 'sg-card card' + (r.thin ? ' thin' : ''), href: '#', 'aria-label': `${r.label}: median ${fmtPx(med)}, ${x.add_k ?? 0} unusual OI additions and ${x.red_k ?? 0} reductions today. Open the sector.`,
      onclick: (ev) => { ev.preventDefault(); goSector(r.key); } },
      h('div', { class: 'sg-h' },
        h('div', { class: 'sg-id' }, h('div', { class: 'sg-code' }, h('b', { text: r.code }), r.thin ? h('span', { class: 'sg-thin', text: 'Thin group' }) : null), h('span', { class: 'sg-name', text: r.label })),
        h('span', { class: 'sg-pw' }, h('span', { class: 'sg-p ' + tone, text: fmtPx(med) }), ocChip(x.oc_med))),
      chart,
      h('div', { class: 'sg-f' },
        icon(ICON.people, 16),
        h('div', { class: 'sg-kv' }, h('span', { text: 'Breadth' }), h('b', { class: tone, text: `${Math.round(x.pct_up ?? 0)}% up` })),
        h('span', { class: 'sg-sp' }, breadthSpark),
        h('div', { class: 'sg-kv r' }, h('span', { text: 'Net OI' }), h('b', { class: !isNum(x.oi_med) || x.oi_med === 0 ? '' : x.oi_med > 0 ? 'oadd' : 'ored', text: fmtSigned(x.oi_med, 2, '%') }))));
    return cardEl;
  });
  return h('section', { class: 'sgrid-wrap', 'aria-label': 'Sector-by-sector OI build-up' },
    h('div', { class: 'sg-top' },
      h('div', { class: 'sg-title' },
        h('div', { class: 'sg-tl' }, h('h2', { text: 'Sector-by-sector OI build-up' }), h('span', { class: 'pc-sub', text: 'Price above · Qualifying addition and reduction events below' })),
        h('p', { text: `${rows.length} sectors · ${only ? 'largest first' : 'most net OI additions first'} · bars share one scale (max ${max} per candle) · click a card for its stocks` })),
      h('div', { class: 'sg-leg' },
        h('span', {}, h('i', { style: { background: v('oiadd') } }), 'Green: OI additions above their own average'),
        h('span', {}, h('i', { style: { background: v('oired') } }), 'Red: OI reductions above their own average'),
        h('span', {}, h('i', { class: 'ln', style: { background: v('price') } }), 'Line: sector median price %'))),
    h('div', { class: 'sgrid' }, ...cards));
}
