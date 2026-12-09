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
test('approved four-card workspace and split columns are retained',()=>{
  for(const name of ['band-momentum','band-participation','band-convergence','band-location','OI Share','Breadth','Top Constituents','sectorSearch','expandAllBtn'])
    assert.ok(approvedMarkup.includes(name),name);
  for(const [,id] of js.matchAll(/\$\('([^']+)'\)/g))assert.ok(approvedMarkup.includes('id="'+id+'"'),'Missing template binding: '+id);
});
test('approved renderer uses native snapshot and sector data, not demonstration calculations',()=>{
  for(const v of ['const VITALS','const SECTORS','timeScale','price * 2.2'])assert.ok(!js.includes(v),v);
  for(const v of ['pulseSectorDatasets(a,t)','gNow(mkt(),a)','stockValue(c,t,','keyRows(a)','lineSegments(pp,xs,tf)'])assert.ok(js.includes(v),v);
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
test('homepage uses All Stocks numeric typography and retains compact constituent typography',()=>{
  assert.ok(approvedCSS.includes("--font-sans: 'MP Digits', Inter, Arial, sans-serif"));
  assert.ok(approvedMastCSS.includes("src:local('Arial Bold'),local('Arial-BoldMT')"));
  assert.ok(approvedMastCSS.includes('unicode-range:U+0030-0039'));
  assert.ok(approvedCSS.includes('font-size: 14px !important'));
  assert.ok(approvedCSS.includes('font-size:12px !important'));
  assert.ok(approvedCSS.includes('calc(var(--mp-stock-value-size) - 1px)'));
  assert.ok(approvedCSS.includes('.constituents-cell *'));
  assert.ok(approvedCSS.includes('.sector-col-head > :nth-child(6)'));
  const app=fs.readFileSync(new URL(base+'../app.css',import.meta.url),'utf8');
  assert.ok(app.includes('--mp-stock-value-size:clamp(13px,.86vw,16px)'));
  assert.ok(app.includes('--mp-value-size:var(--mp-stock-value-size)'));
  assert.ok(approvedCSS.includes('.c-suf {font-size:12px !important;font-weight:500;}'));
  assert.ok(approvedMastCSS.includes('#tabbar,#railWrap,#mbar,#main'));
  assert.ok(!js.includes('fonts.googleapis.com'));
});

test('compact chart axis labels retain matching drawing and pointer gutters',()=>{
  assert.ok(approvedCSS.includes('svg text.pulse-axis-number {font-size:10px'));
  assert.ok(approvedCSS.includes('.plot-area > .plot-svg {position:absolute'));
  assert.ok(js.includes('label.getBBox()'));
  assert.ok(approvedMastCSS.includes('font-family:var(--pulse-home-font) !important;font-size:12px !important'));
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
  const src=js.slice(js.indexOf('export function axisLabelOffset'),js.indexOf('function ensureMasthead')).replace('export function','function');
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
