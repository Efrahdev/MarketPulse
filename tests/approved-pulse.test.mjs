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
