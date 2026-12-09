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

test('numeric chart labels use the shared value scale and matching drawing and pointer gutters',()=>{
  assert.ok(approvedCSS.includes('svg text.pulse-axis-number {font-size:var(--pulse-number-size)'));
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
