import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'../src/market_pulse/web/static/legacy');
const js=f=>fs.readFileSync(path.join(root,'js',f),'utf8');
const mod=await import('data:text/javascript;base64,'+Buffer.from(js('stockfilters.js')).toString('base64'));
const {matchesRanges,parseRange}=mod;
const getters={m:r=>r.m,rs:r=>r.rs,loc:r=>r.loc,ss:r=>r.ss};
test('compound ranges, inclusive endpoints, negative relative strength',()=>{
  const rule={m:{min:70,max:90},rs:{min:null,max:0}};
  assert.equal(matchesRanges({m:70,rs:-2},rule,getters),true);
  assert.equal(matchesRanges({m:90,rs:0},rule,getters),true);
  assert.equal(matchesRanges({m:91,rs:-2},rule,getters),false);
  assert.equal(matchesRanges({m:80,rs:1},rule,getters),false);
});
test('missing/NaN values never pass active numerical filters',()=>{
  for(const m of [null,undefined,NaN,Infinity,'70'])assert.equal(matchesRanges({m},{m:{min:0,max:null}},getters),false);
  assert.equal(matchesRanges({m:null},{},getters),true);
});
test('categorical OR within a column and AND across columns',()=>{
  const rule={loc:{values:['Above PDH','Above PDV']},ss:{values:['1','2']}};
  assert.equal(matchesRanges({loc:'Above PDV',ss:1},rule,getters),true);
  assert.equal(matchesRanges({loc:'Above PDV',ss:0},rule,getters),false);
  assert.equal(matchesRanges({loc:null,ss:1},rule,getters),false);
});
test('range validation: blanks, zero, negatives and invalid intervals',()=>{
  assert.deepEqual(parseRange('','0'),{min:null,max:0});
  assert.deepEqual(parseRange('-5','0'),{min:-5,max:0});
  for(const [a,b] of [['',''],['abc','5'],['10','2'],['Infinity','']])assert.equal(parseRange(a,b),null);
});
test('ledger excludes RVOL and has RS5 before RS20',()=>{
  const s=js('stocks.js').split('function colDefs(')[1].split('function pdPts(')[0];
  assert.doesNotMatch(s, /key: 'rvol'/);
  assert.ok(s.indexOf("key: 'rs5'")<s.indexOf("key: 'rs20'"));
  assert.match(s,/w: 132, get:/);
});
test('canonical route and list-only renderer wiring',()=>{
  assert.match(js('core.js'),/openTab\('stock', \{ sym: key \}\)/);
  assert.match(js('links.js'),/tab === 'stocks' && q.get\('sym'\) \? 'stock'/);
  const render=js('stocks.js').split('export function renderStocks(')[1].split('export function renderStockPage(')[0];
  assert.doesNotMatch(render,/detailCard\(/);
  assert.match(js('app.js'),/stock: renderStockPage/);
});
test('OI bars use common baseline and theme tokens (static stylesheet check)',()=>{
  const css=fs.readFileSync(path.join(root,'app.css'),'utf8');
  const terminal=css.split('/* All Stocks terminal.')[1];
  assert.match(terminal,/\.oid-run \{[^}]*align-items:end/);
  assert.match(terminal,/\.oid-run i\.add \{ background:var\(--up\)/);
  assert.match(terminal,/\.oid-run i\.red \{ background:var\(--down\)/);
  assert.match(terminal,/\.oid-run i \{[^}]*height:12px/);
});
