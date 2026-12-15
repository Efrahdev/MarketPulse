import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';

const base='../src/market_pulse/web/static/legacy/js/';
const get=name=>fs.readFileSync(new URL(base+name,import.meta.url),'utf8');
const js=get('approved-pulse.js'), style=get('approved-pulse-style.js');
const {approvedCSS,approvedMarkup,approvedMastCSS}=new Function(
  style.replace(/^export const /gm,'const ')+';return {approvedCSS,approvedMarkup,approvedMastCSS};')();

test('approved renderer and design tokens parse',()=>{
  assert.doesNotThrow(()=>new Function(js.replace(/^import .*;\s*$/gm,'').replace(/^export function /gm,'function ')));
  assert.ok(approvedCSS.includes(':host([data-palette="classic"][data-mode="light"])'));
  assert.ok(approvedCSS.includes(':host([data-palette="cobalt"][data-mode="light"])'));
  assert.ok(approvedCSS.includes(':host([data-mode="dark"])'));
  assert.ok(approvedMastCSS.includes('html:has(.approved-pulse-host)'));
});
test('four cards on the left: Momentum, Participation, the compact Price card, then OI · RVOL; one PD strip above',()=>{
  for(const name of ['band-momentum','band-participation','band-price','band-oirvol','OI Share','Breadth','Top Constituents','sectorSearch','expandAllBtn'])
    assert.ok(approvedMarkup.includes(name),name);
  for(const gone of ['band-convergence','band-location','levelsList','lgPrice'])assert.ok(!approvedMarkup.includes(gone),gone);
  const stack=approvedMarkup.slice(approvedMarkup.indexOf('id="syncStack"'));
  const order=['band-momentum','band-participation','band-price','band-oirvol'].map(c=>stack.indexOf(c));
  assert.deepEqual([...order].sort((a,b)=>a-b),order);                       // OI · RVOL is the fourth and last card
  assert.equal((approvedMarkup.match(/class="pd-strip"/g)||[]).length,1);    // exactly one PD strip
  assert.ok(approvedMarkup.indexOf('class="pd-strip"')<approvedMarkup.indexOf('class="twin-grid"'));  // between the timeline and the cards
  assert.ok(js.includes("const bands=[{plot:$('plotMomentum')},{plot:$('plotParticipation')},{plot:$('plotPrice')},{plot:$('plotOiRvol')}];"));
  for(const [,id] of js.matchAll(/\$\('([^']+)'\)/g))assert.ok(approvedMarkup.includes('id="'+id+'"'),'Missing template binding: '+id);
});
test('approved renderer uses native snapshot and sector data, not demonstration calculations',()=>{
  for(const v of ['const VITALS','const SECTORS','timeScale','price * 2.2'])assert.ok(!js.includes(v),v);
  for(const v of ['pulseSectorDatasets(a,t)','gNow(mkt(),a)','stockValue(c,t,','keyRows(a)','lineSegments(pairs,xs,tf)'])assert.ok(js.includes(v),v);
  assert.ok(get('participation-ruler.js').includes('export { datasets as pulseSectorDatasets };'));
});
test('the Pulse home view mounts the approved native workspace and retains pattern cards',()=>{
  const pulse=get('pulse.js');
  assert.ok(pulse.includes('approvedPulse(a, later, { keyRows })'));
  assert.ok(pulse.includes('pulsePatterns(later, rt)'));
});
test('unavailable, silent, and dual-direction constituents are distinguished',()=>{
  for(const v of ["sec.unknownN,'unknown'","sec.silentN,'silent'","dual.add(c.sym)","sec.pct==null?'—'","model.highReady"])assert.ok(js.includes(v),v);
});

test('alignment guide is plot-only, dashed, non-interactive and does not dim candles on hover',()=>{
  assert.ok(approvedCSS.includes('.crosshair-layer {display:none !important;}'));
  assert.ok(approvedCSS.includes('stroke-dasharray:3 4'));
  assert.ok(approvedCSS.includes('pointer-events:none;stroke:var(--ink-secondary)'));
  assert.ok(js.includes("class:'plot-alignment-guide'"));
  assert.ok(js.includes("y1:top,y2:bottom"));
  assert.ok(js.includes("g.cursor.setAttribute('x1',x)"));
  assert.ok(!js.includes("hovered!=null&&i!==t"));
  assert.ok(!js.includes("crosshairBand').style"));
});
test('Home uses the shared type tokens: the timeline digit face for numbers, one text face, one scale',()=>{
  const type=fs.readFileSync(new URL(base+'../type.css',import.meta.url),'utf8');
  assert.ok(type.includes("@font-face {font-family:'MP Digits';src:local('Arial Bold'),local('Arial-BoldMT')"));
  assert.ok(type.includes('unicode-range:U+0030-0039'));
  assert.ok(type.includes("--mp-font: 'MP Digits', var(--mp-font-text);"));
  assert.ok(approvedCSS.includes("--font-sans: var(--mp-font, 'MP Digits', Rubik, Inter, Arial, sans-serif);"));
  assert.ok(approvedCSS.includes('font-family: var(--font-sans) !important;\n  font-size: var(--mp-size-body, 13px) !important;'));
  assert.ok(!/font-family:\s*Inter/.test(approvedCSS),'no Inter-only rule left inside the Home workspace');
  assert.ok(!/Inter,'Segoe UI'/.test(approvedMastCSS),'no Inter-only rule left on the Home page');
  assert.ok(approvedCSS.includes('.constituents-cell *'));
  assert.ok(approvedCSS.includes('.sector-col-head > :nth-child(6)'));
  assert.ok(approvedCSS.includes('.c-suf {font-size:var(--mp-size-label, 12px) !important;font-weight:500;}'));
  // shared chrome is no longer restyled on Home only; type.css sets it on every tab
  assert.ok(!approvedMastCSS.includes('#tabbar,#railWrap,#mbar'));
  assert.ok(!/\.brand-n\{font:/.test(approvedMastCSS));
  assert.ok(approvedMastCSS.includes(':is(#main,#feedStatus,#notices,.foot,#tip,#tray,#logSheet)'));
  assert.ok(approvedCSS.includes(':host .sector-title {\n  font-size:var(--mp-size-h1, 20px) !important;font-weight:var(--mp-weight-h1, 650);'));
  assert.ok(!js.includes('fonts.googleapis.com'));
});

test('compact chart axis labels retain matching drawing and pointer gutters',()=>{
  assert.ok(approvedCSS.includes('svg text.pulse-axis-number {font-size:var(--mp-size-axis, 11px)'));
  assert.ok(approvedCSS.includes('.plot-area > .plot-svg {position:absolute'));
  assert.ok(js.includes('label.getBBox()'));
  assert.ok(approvedMastCSS.includes('font-family:var(--pulse-home-font) !important;font-size:12px !important'));
  assert.ok(js.includes('bottom=H-(k===4||k===3&&priceBig()?24:12)'));               // hour labels sit under the last card, and under the expanded Price chart
  assert.ok(js.includes("class:'pulse-axis-number'"));
  assert.ok(js.includes('slotPixel(raw.xs[t],open,close,w,tf,PL,PR)'));
  assert.ok(js.includes('slotPixel(raw.xs[t],open,close,rect.width,tf,PL,PR)'));
  assert.ok(js.includes('slotPixel(raw.xs[best],open,close,rect.width,tf,PL,PR)'));
  const source=get('precision-pulse.js');
  const math=source.slice(source.indexOf('export function slotPixel'),source.indexOf('export function precisionPulse')).replaceAll('export function','function');
  const {slotPixel}=new Function('const PL=36,PR=32;'+math+';return {slotPixel}')();
  assert.ok(Math.abs(slotPixel(555,555,930,420,15,49,44)-(49+(420-49-44)/50))<1e-9);
  assert.ok(Math.abs(slotPixel(915,555,930,420,15,49,44)-(420-44-(420-49-44)/50))<1e-9);
});

test('constituent tokens never append a null child; real scores and crown remain',()=>{
  const src=js.slice(js.indexOf('  function token('),js.indexOf('  function track('));
  const token=new Function('btn','span','scoreText','openStock',src+';return token;')(
    ()=>({children:[],append(...x){this.children.push(...x.map(String));}}),
    (cls,value)=>String(value),c=>String(c.score),()=>{});
  assert.deepEqual(token({sym:'PAGEIND',score:2,isCrown:false},'steady','pos').children,['PAGEIND','2']);
  assert.deepEqual(token({sym:'PAGEIND',score:0,isCrown:true},'steady','pos').children,['PAGEIND','0','']);
});

test('axis ink bounds stay inside the plot for edge labels',()=>{
  const src=js.slice(js.indexOf('export function axisLabelOffset'),js.indexOf('// A cleared filter')).replace('export function','function');
  const offset=new Function(src+';return axisLabelOffset;')();
  for(const box of [{x:-5,y:-4,width:42,height:12},{x:300,y:96,width:32,height:12},{x:50,y:20,width:20,height:10}]){
    const {dx,dy}=offset(box,320,100);
    assert.ok(box.x+dx>=2&&box.x+dx+box.width<=318);
    assert.ok(box.y+dy>=2&&box.y+dy+box.height<=98);
  }
});
test('all six sector sorts are deterministic, toggle direction and keep missing data last',()=>{
  const src=js.slice(js.indexOf('export function sortPulseSectors'),js.indexOf('// Adjust actual SVG ink bounds')).replace('export function','function');
  const sort=new Function('metric','isNum',src+';return sortPulseSectors;')((c,mode)=>mode==='steady'?c.score:c.k,Number.isFinite);
  const mk=(key,code,mapIdx,pct,activeN,addN,redN,denom,k,score)=>({key,code,mapIdx,pct,activeN,addN,redN,denom,all:k==null?[]:[{k,score}]});
  const rows=[mk('a','Z',0,80,4,4,0,5,2,90),mk('b','A',1,50,10,1,9,20,6,70),mk('c','M',2,0,0,0,0,3,null,null),mk('d','B',3,null,0,0,0,2,null,null)];
  const keys=(key,dir,mode)=>sort(rows,key,dir,mode).ordered.map(s=>s.key);
  assert.deepEqual(keys('rank',1),['a','b','c','d']);
  assert.deepEqual(keys('rank',-1),['d','c','b','a']);
  assert.deepEqual(keys('sector',1),['b','d','c','a']);
  assert.deepEqual(keys('sector',-1),['a','c','d','b']);
  assert.deepEqual(keys('share',1),['c','b','a','d']);
  assert.deepEqual(keys('share',-1),['a','b','c','d']);
  assert.deepEqual(keys('breadth',-1),['b','a','c','d']);
  assert.deepEqual(keys('breadth',1),['c','a','b','d']);
  assert.deepEqual(keys('trend',-1),['a','c','b','d']);
  assert.deepEqual(keys('trend',1),['b','c','a','d']);
  assert.deepEqual(keys('constituents',-1,'unusual'),['b','a','c','d']);
  assert.deepEqual(keys('constituents',1,'unusual'),['a','b','c','d']);
  assert.deepEqual(keys('constituents',-1,'steady'),['a','b','c','d']);
  assert.equal(sort(rows,'sector',1).ranks.get('a'),1);
  assert.deepEqual(rows.map(s=>s.key),['a','b','c','d']);
});
test('sector headers and rows occupy one scrollport with a shared centred grid',()=>{
  assert.ok(approvedMarkup.includes('class="sector-scroll" id="sectorScroll"'));
  assert.ok(approvedCSS.includes('.sector-scroll > .sector-body {overflow:visible;max-height:none;flex:none;}'));
  assert.ok(approvedCSS.includes('.sector-grid-cols > * {min-width:0;text-align:center;justify-self:stretch;}'));
  assert.ok(js.includes('UI.sort.key===key?-UI.sort.dir:initial'));
  assert.ok(js.includes("button.setAttribute('aria-pressed',String(on))"));
});

test('clear all removes classification badges, restores every sector and keeps selected sort',()=>{
  const src=js.slice(js.indexOf('function sectorFilterPass'),js.indexOf('function ensureMasthead'));
  const {sectorFilterPass,sectorTagText,selectSectorFilter}=new Function(src+';return {sectorFilterPass,sectorTagText,selectSectorFilter};')();
  const clash={activeN:7,addN:5,redN:2,regime:'clash'},red={activeN:2,addN:0,redN:2,regime:'clash'},active={activeN:3,regime:'breadth'},quiet={activeN:0,regime:'breadth'};
  const rows=[clash,red,active,quiet];
  const ui={filter:'clashes',search:'TEX',sort:{key:'trend',dir:1}},search={value:'TEX'},sort=ui.sort;
  assert.deepEqual(rows.filter(s=>sectorFilterPass(s,ui.filter)),[clash,red]);
  assert.equal(sectorTagText(clash,ui.filter),'CLASH');
  assert.equal(sectorTagText(red,ui.filter),'HIGH RED');
  selectSectorFilter(ui,search,'clear');
  assert.equal(ui.filter,null);
  assert.equal(ui.search,'');
  assert.equal(search.value,'');
  assert.equal(ui.sort,sort);
  assert.deepEqual(rows.filter(s=>sectorFilterPass(s,ui.filter)),rows);
  for(const s of rows)assert.equal(sectorTagText(s,ui.filter),null);
  selectSectorFilter(ui,search,'active');
  assert.deepEqual(rows.filter(s=>sectorFilterPass(s,ui.filter)),[clash,red,active]);
  assert.equal(sectorTagText(clash,ui.filter),'CLASH');
  selectSectorFilter(ui,search,'all');
  assert.deepEqual(rows.filter(s=>sectorFilterPass(s,ui.filter)),rows);
  assert.equal(sectorTagText(red,ui.filter),'HIGH RED');
  assert.ok(approvedMarkup.includes('data-filter="clear"'));
  assert.ok(js.includes("b.classList.toggle('active',selected)"));
  assert.ok(js.includes("b.dataset.filter==='clear')b.removeAttribute('aria-pressed')"));
});
test('breadth split has one pair of parentheses, a single space and separate colour classes',()=>{
  const src=js.slice(js.indexOf('function breadthBreakdown'),js.indexOf('function selectSectorFilter'));
  const span=(cls,text)=>({cls,text});
  const node=(tag,attrs,...children)=>({tag,attrs,children:children.filter(c=>c!=null)});
  const make=new Function('span','node',src+';return breadthBreakdown;')(span,node);
  const both=make({activeN:7,addN:5,redN:2});
  assert.deepEqual(both.children,['(',{cls:'b-add',text:'+5'},' ',{cls:'b-red',text:'−2'},')']);
  const str=o=>o?.children.map(c=>typeof c==='string'?c:c.text).join('');
  assert.equal(str(both),'(+5 −2)');
  assert.equal(str(make({activeN:5,addN:5,redN:0})),'(+5)');
  assert.equal(str(make({activeN:2,addN:0,redN:2})),'(−2)');
  assert.equal(make({activeN:0,addN:0,redN:0}),null);
});
test('only sector and constituent row contents are left aligned; headers and other columns remain centred',()=>{
  assert.ok(approvedCSS.includes('.sector-grid-cols > * {min-width:0;text-align:center;justify-self:stretch;}'));
  assert.ok(approvedCSS.includes('.sector-row .sec-id-cell {align-items:flex-start;text-align:left;}'));
  assert.ok(approvedCSS.includes('.sector-row .constituents-cell {justify-content:flex-start;text-align:left;}'));
  assert.ok(approvedCSS.includes('.sector-row .breadth-cell {justify-content:center;}'));
  assert.ok(approvedCSS.includes('.sector-sort-btn {display:grid;'));
  assert.ok(js.includes("UI.sort.key===key?-UI.sort.dir:initial"));
});

test('pattern tables use the approved upper workspace width and vertical stack',()=>{
  const width=approvedCSS.match(/\.workspace \{padding-inline:0; max-width:(\d+px);\}/)[1];
  assert.ok(approvedMastCSS.includes('width:100%;max-width:'+width+';min-width:0;align-self:center;'));
  assert.ok(approvedMastCSS.includes('margin-inline:auto;padding:0;gap:14px;'));
  assert.ok(approvedMastCSS.includes('display:flex;flex-direction:column;'));
  assert.ok(approvedMastCSS.includes('width:100%;min-width:0;max-width:100%;overflow-x:auto;'));
  assert.ok(get('oi.js').includes("patternCards(later, ['conv', 'steady', 'shock'], true, rotation)"));
});
test('pattern cards reuse authoritative palette declarations for every mode',()=>{
  const rules=[...approvedCSS.slice(0,approvedCSS.indexOf('RESET & BASE')).matchAll(/^[ \t]*:host(?:\(([^)]*)\))?\s*\{([^}]+)\}/gm)];
  assert.equal(rules.length,6);
  for(const [,selector='',declarations] of rules){
    const root=selector.replace('[data-palette="classic"]','[data-pulse-palette="classic"]').replace('[data-palette="cobalt"]',':not([data-pulse-palette="classic"])').replace('[data-mode="light"]',':not(.mp-dark)').replace('[data-mode="dark"]','.mp-dark');
    assert.ok(approvedMastCSS.includes('html'+root+' #main .pulse-pattern-type {'+declarations+'}'));
  }
  for(const x of ['--surface:var(--bg-surface)','--up:var(--pos-ink)','--down:var(--neg-ink)','--oiadd:var(--pos-solid)','--oired:var(--neg-solid)','border:1px solid var(--border-card);border-radius:var(--radius-md)','box-shadow:var(--shadow-card)','background:var(--bg-surface-hover)'])assert.ok(approvedMastCSS.includes(x),x);
});
test('pattern typography uses the shared number sizing, text face and chip styles',()=>{
  assert.ok(approvedMastCSS.includes('--pulse-number-size:calc(var(--mp-stock-value-size) - 1px)'));
  assert.ok(approvedMastCSS.includes('font-family:var(--pulse-home-font) !important;\n  font-size:var(--mp-size-body,13px) !important;'));
  assert.ok(approvedMastCSS.includes('font-family:var(--pulse-home-font) !important;\n  font-size:1em !important;'));
  assert.ok(approvedMastCSS.includes('.oc-caps :is(.cap,.cap *)'));
  assert.ok(approvedMastCSS.includes('font-family:var(--pulse-home-font) !important;font-size:12px !important;'));
  assert.ok(approvedMastCSS.includes('.oc-sh,.oc-sh.r,.oc-sh.oc-stk'));
});

test('OI by Sector starts in the cleared state with all sectors and no classification tags',()=>{
  const declaration=js.split('\n').find(line=>line.startsWith('const UI='));
  const ui=new Function(declaration+';return UI;')();
  assert.equal(ui.filter,null);
  assert.equal(ui.search,'');
  assert.deepEqual(ui.sort,{key:'share',dir:-1});
  const src=js.slice(js.indexOf('function sectorFilterPass'),js.indexOf('function breadthBreakdown'));
  const {sectorFilterPass,sectorTagText}=new Function(src+';return {sectorFilterPass,sectorTagText};')();
  for(const sec of [{activeN:7,regime:'clash',addN:5,redN:2},{activeN:2,regime:'clash',addN:0,redN:2},{activeN:0,regime:'breadth'}]){
    assert.ok(sectorFilterPass(sec,ui.filter));
    assert.equal(sectorTagText(sec,ui.filter),null);
  }
  assert.ok(!approvedMarkup.includes('class="f-pill active"'));
});

// ---- Owner brief (15 Dec 2026): the PD strip keeps the former levels card's arithmetic exactly.
const isNum=v=>typeof v==='number'&&Number.isFinite(v);
const sign=v=>isNum(v)?(v>0?'+':v<0?'−':'')+Math.abs(v).toFixed(0):'—';
const pdSrc=js.slice(js.indexOf('export function pdItems'),js.indexOf('const hue=')).replace('export function','function');
const {pdItems}=new Function('isNum','sign',pdSrc+';return {pdItems};')(isNum,sign);
// The former levels card, verbatim (main e46dfa7, structural()):
function oldLevel(r){
  const share=isNum(r.k)&&r.n>0?100*r.k/r.n:null,was=isNum(r.pk)&&r.pn>0?100*r.pk/r.pn:null;
  const comparable=isNum(r.n)&&isNum(r.pn)&&r.pn>0&&Math.abs(r.n-r.pn)/r.pn<=.1;
  const delta=comparable&&isNum(r.k)&&isNum(r.pk)?r.k-r.pk:null;
  const tone=!isNum(delta)||!delta?'flat':r.good===0?'flat':delta*r.good>0?'pos':'neg';
  const pill=isNum(delta)?sign(delta):!comparable&&isNum(r.pk)&&isNum(r.k)?'n/c':'—';
  return {share,was,comparable,delta,tone,pill,pct:share==null?'—':Math.round(share)+'%'};
}
test('PD strip values equal the former levels card on every edge case',()=>{
  const cases=[
    {ac:'PDH',k:41,n:200,pk:36,pn:198,good:1},{ac:'PDV',k:120,n:200,pk:130,pn:200,good:1},
    {ac:'PDL',k:12,n:200,pk:9,pn:200,good:-1},{ac:'PDL',k:8,n:200,pk:9,pn:200,good:-1},
    {ac:'RVOL',k:30,n:180,pk:22,pn:180,good:0},{ac:'PDH',k:41,n:200,pk:30,pn:150,good:1},   // base moved >10%: n/c
    {ac:'PDH',k:5,n:0,pk:4,pn:0,good:1},{ac:'PDV',k:null,n:null,pk:null,pn:null,good:1},
    {ac:'PDH',k:7,n:100,pk:7,pn:100,good:1},{ac:'PDH',k:7,n:100,pk:undefined,pn:undefined,good:1},
    {ac:'PDL',k:0,n:220,pk:0,pn:210,good:-1},{ac:'PDH',k:51,n:200,pk:50,pn:181.8,good:1}];
  for(const r of cases){
    const got=pdItems([r])[0],want=oldLevel(r);
    for(const k of Object.keys(want))assert.deepEqual(got[k],want[k],r.ac+' '+k+' '+JSON.stringify(r));
  }
});
test('the PD strip shows label, percentage and (change) only, and keeps counts, threshold and drill-down',()=>{
  assert.ok(js.includes("label,span('pd-value mono',r.pct),span('pd-delta mono '+r.tone,'('+r.pill+')')"));
  assert.ok(js.includes("clickable=t==null&&r.k>0&&vfOk(r.vf)&&isNum(vfCount(r.vf))"));
  assert.ok(js.includes("btn('pd-label',r.ac,()=>openVital(r.vf)"));
  assert.ok(js.includes("n(r.k)+' of '+n(r.n)+' valid'"));
  assert.ok(js.includes("['RVOL','ABOVE '+cfg().rvol_active,'rvol','rvol',0]"));
  assert.ok(!/level-track|level-fill|level-was-marker/.test(js));                      // no decorative bars or markers
  assert.ok(approvedCSS.includes('--pd-h:calc(var(--pd-base, 30px) * 1.1);'));          // the region is 10% taller than a card header
});
test('the compact Price card draws NIFTY 50 15-minute OHLC candles only: no median line, badge or legend',()=>{
  const price=js.slice(js.indexOf('}else if(k===3){'),js.indexOf('series(getRV,yr,rv,1.75)'));
  assert.ok(js.includes("const candles=indexCandles(raw.benchBy?.NIFTY,ts);"));        // NIFTY 50's existing benchmark record, no new fetch
  assert.ok(js.includes("const CUP='var(--cup, #089981)',CDN='var(--cdn, #F23645)';"));
  assert.ok(price.includes("const vals=[...candles.values()].flatMap(k=>[k.h,k.l]).filter(isNum);"));   // scale from the candles alone
  assert.ok(!/q\.med|polyline|polygon|lineSegments|series\(/.test(price));             // no other series in this card
  assert.ok(price.includes("'NIFTY 50 15-minute candles unavailable'"));               // no candles: said plainly, nothing else drawn
  assert.ok(price.includes("const lastK=[...pts].reverse().map(p=>candles.get(p.t)).find(Boolean);"));  // tag = last candle's close
  assert.ok(!/priceBadge|lgMed|lgIdx|series-med\)/.test(js));
  assert.ok(approvedMarkup.includes('NIFTY 50 · 15-minute OHLC · % of previous close'));
  assert.ok(!/id="priceBadge"|id="lgMed"|id="lgIdx"|Median stock/.test(approvedMarkup));
  const card=approvedMarkup.slice(approvedMarkup.indexOf('band-price'),approvedMarkup.indexOf('CARD 4'));
  assert.ok(!card.includes('card-legend')&&!card.includes('status-chip'));
  assert.ok(js.includes("const read=t=>t>=0?st(group,t):{};"));                      // the median reading is still computed for the rest of Home
  assert.ok(approvedCSS.includes('.band-price .plot-area {flex:none;height:clamp(68px,19.2cqw,175px);min-height:68px;}'));
  // OI and RVOL keep their own series, scales and drill-downs in the fourth card
  assert.ok(js.includes("series(getRV,yr,rv,1.75);series(q=>q.oi_med,y,oi,2);"));
  assert.ok(js.includes("setText('lgOi',percent(q.oi_med));setText('lgRvol',isNum(q.rvol_med)?fmt(q.rvol_med/100,2)+'×':'—');"));
  // stock detail keeps its own candle pair
  const sc=fs.readFileSync(new URL(base+'../stockcard.css',import.meta.url),'utf8');
  assert.ok(sc.includes('--volc:#b3c5d6; --dlvc:#4a779e; --cup:#089582; --cdn:#e64c5d;'));
});
test('indexCandles returns the benchmark record\'s own OHLC as % of its previous close, and invents nothing',()=>{
  const src=js.slice(js.indexOf('export function indexCandles'),js.indexOf('export function pdItems')).replace('export function','function');
  const val=(m,key,t)=>(m&&m.m[key]?m.m[key][t]:null);
  const {indexCandles}=new Function('isNum','val',src+';return {indexCandles};')(isNum,val);
  const rec={m:{pd_close:[25000,25000,25000,null],candle_open:[25000,25100,25080,25000],candle_high:[25150,25120,25100,25010],
    candle_low:[24950,25050,null,24990],close:[25100,25060,25090,25005]}};
  const got=indexCandles(rec,[0,1,2,3]);
  assert.deepEqual([...got.keys()],[0,1]);                      // missing low (2) or previous close (3): no candle
  const near=(a,b)=>assert.ok(Math.abs(a-b)<1e-12,a+' vs '+b);
  near(got.get(0).o,0);near(got.get(0).h,.6);near(got.get(0).l,-.2);near(got.get(0).c,.4);assert.equal(got.get(0).up,true);
  near(got.get(1).o,.4);near(got.get(1).c,.24);assert.equal(got.get(1).up,false);
  assert.equal(indexCandles(undefined,[0]).size,0);
});
test('Home explanations sit behind (i) notes, and the footer is status only',()=>{
  assert.ok(js.includes("$('pdInfoSlot').replaceChildren(pulseInfo('pd-strip-info','Previous-day levels'"));
  assert.ok(js.includes("$('footInfoSlot').replaceChildren(pulseInfo('pulse-chart-help','Using the charts'"));
  assert.ok(js.includes("setText('footerStatus',t!=null?'Preview · '+scan(t):picked?'Snapshot · '+picked.size+' picked':scan(i));"));
  assert.ok(!approvedMarkup.includes('kbd-hint'));
  assert.ok(js.includes("shadow.addEventListener('keydown',e=>{if(e.key==='Escape'&&!popOpen()){"));   // Esc closes a note without resetting Home
});

test('Price card expands like Atlas: same chart element in a 75% dialog, no new fetch, Escape and X close and restore',()=>{
  // The Atlas expand mark, a dialog sized to about three quarters of a desktop viewport, and a full-width phone size.
  assert.ok(js.includes("'M9.5 2.5h4v4M6.5 13.5h-4v-4M13.5 2.5 9 7M2.5 13.5 7 9'"));
  assert.ok(js.includes("'aria-haspopup':'dialog','aria-controls':'priceDlg','aria-expanded':'false'"));
  assert.ok(approvedCSS.includes('dialog.price-dlg{width:75vw;height:75vh;'));
  assert.ok(approvedCSS.includes('@media(max-width:900px){dialog.price-dlg{width:96vw;height:86vh;}}'));
  assert.ok(approvedCSS.includes('@media(prefers-reduced-motion:reduce){dialog.price-dlg[open]'));
  // One chart element moves in and back, so data, interval and interactions are the card's own.
  const open=js.slice(js.indexOf('  function openPrice('),js.indexOf('  function closePrice('));
  assert.ok(open.includes('priceBody.append(pricePlot)'));
  assert.ok(open.includes('priceDlg.showModal()'));
  assert.ok(!/api\(|fetch\(|setInterval|setTimeout|EventSource|WebSocket|addEventListener/.test(open));   // reopening adds no request, subscription, timer or listener
  const restore=js.slice(js.indexOf('  function restorePrice('),js.indexOf("  expandBtn.addEventListener('click'"));
  assert.ok(restore.includes('priceCard.append(pricePlot)'));
  assert.ok(restore.includes('expandBtn.focus({preventScroll:true});window.scrollTo({top:UI.priceScroll});'));
  assert.ok(restore.includes('if(!root.isConnected)return;'));
  // Close: the X, the backdrop, Escape on the dialog (cancel) and Escape on the focused chart; Home's own Escape waits.
  assert.ok(js.includes("priceX.addEventListener('click',closePrice);"));
  assert.ok(js.includes("priceDlg.addEventListener('cancel',e=>{e.preventDefault();closePrice();});"));
  assert.ok(js.includes("priceDlg.addEventListener('click',e=>{if(e.target===priceDlg)closePrice();});"));
  assert.ok(js.includes("if(e.key==='Escape'&&plot===pricePlot&&priceDlg.open){e.preventDefault();e.stopPropagation();closePrice();return;}"));
  assert.ok(js.includes('const popOpen=()=>{if(priceDlg.open)return true;'));
  // A data render while open reopens it without animation; leaving Home forgets it.
  assert.ok(js.includes('if(!activeHost?.isConnected)UI.priceOpen=false;'));
  assert.ok(js.includes('if(UI.priceOpen)openPrice(true);'));
  // The card's heading is reused as is (cloned), not rewritten.
  assert.ok(js.includes("priceHead.querySelector('.card-title-wrap').cloneNode(true)"));
});
