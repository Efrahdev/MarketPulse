import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'../src/market_pulse/web/static/legacy');
const js=f=>fs.readFileSync(path.join(root,'js',f),'utf8');
const mod=await import('data:text/javascript;base64,'+Buffer.from(js('stockfilters.js')).toString('base64'));
const {matchesRanges,parseRange,rotationQuery,readRotation,virtualRange}=mod;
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
  assert.match(s,/w: 184, fr: 1/);
  assert.match(s,/w: 154, fixed: true/);
});
test('canonical route and list-only renderer wiring',()=>{
  assert.match(js('core.js'),/openTab\('stock', \{ sym: key \}\)/);
  assert.match(js('links.js'),/tab === 'stocks' && q.get\('sym'\) \? 'stock'/);
  const render=js('stocks.js').split('export function renderStocks(')[1].split('export function renderStockPage(')[0];
  assert.doesNotMatch(render,/detailCard\(/);
  assert.match(js('app.js'),/stock: renderStockPage/);
});
test('OI paths share baseline and theme-specific colours',()=>{
  const css=fs.readFileSync(path.join(root,'app.css'),'utf8');
  assert.match(css,/\.mp-light \.mp-terminal \{[^}]*--mp-positive:/);
  assert.match(css,/\.mp-dark \.mp-terminal \{[^}]*--mp-positive:/);
  assert.match(css,/\.mp-oi-add \{ stroke:var\(--mp-positive\)/);
  assert.match(css,/\.mp-oi-red \{ stroke:var\(--mp-negative\)/);
  assert.match(js('stocks.js'),/top=cls==='add'\|\|cls==='red'\?2:/);
  assert.match(js('stocks.js'),/paths\[cls\]\+='M'\+xx\+' 15V'\+top/);
});
test('prior completed session fallback accepts supplied actual readings',()=>{
  const req=rotationQuery({date:'2026-12-08',today:'2026-12-08',liveLatest:true,complete:false});
  assert.equal(req.clock,'auto');
  const snap=readRotation({clock:{served:'daily'},workspace:{row:{session:'2026-12-07',provisional:false},stocks:{
    DATAPATTNS:{group_emergence:70.1,momentum:69.2,rs5_pct:2.85,rs20_pct:9.71}
  }}},req);
  assert.equal(snap.session,'2026-12-07');
  assert.equal(snap.map.DATAPATTNS.rs20_pct,9.71);
  assert.equal(snap.map.DATAPATTNS.momentum,69.2);
});
test('fixed historical candle cannot read its own completed close',()=>{
  const req=rotationQuery({date:'2026-12-08',liveLatest:false,complete:false});
  assert.equal(req.clock,'daily');
  assert.equal(req.cutoff,'2026-12-07');
  assert.throws(()=>readRotation({workspace:{row:{session:'2026-12-08'},stocks:{}}},req));
  assert.throws(()=>readRotation({workspace:{row:{session:'2026-12-07',provisional:true},stocks:{}}},req));
});
test('reject malformed stock map, normalise keys without imputing readings',()=>{
  const req={cutoff:'2026-12-08',clock:'auto'};
  assert.throws(()=>readRotation({workspace:{row:{session:'2026-12-07'},stocks:[]}},req));
  const x=readRotation({workspace:{row:{session:'2026-12-07'},stocks:{' abb ':{momentum:null}}}},req);
  assert.equal(x.map.ABB.momentum,null);
});
test('virtualised viewport is bounded and reaches all 218 stocks',()=>{
  assert.deepEqual(virtualRange(218,0,542),{first:0,end:20});
  assert.equal(virtualRange(218,8100,600).end,218);
  assert.deepEqual(virtualRange(0,0,500),{first:0,end:0});
  for(let y=0;y<=8720;y+=40){const {first,end}=virtualRange(218,y,700);assert.ok(first>=0&&end<=218&&end-first<=31);}
});
test('stock ledger root is retained and independent rotation cells patched',()=>{
  assert.match(js('app.js'),/existingLedger \|\| h\(/);
  assert.match(js('stocks.js'),/function patchRotationCells\(/);
  assert.match(js('stocks.js'),/virtualRange\(rows.length/);
});

test('a forming close cannot expose the same day completed snapshot',()=>{
  const req=rotationQuery({date:'2026-12-08',liveLatest:true,complete:false,atClose:false});
  const payload={workspace:{row:{session:'2026-12-08',provisional:false},stocks:{ABB:{momentum:72.6}}}};
  assert.throws(()=>readRotation(payload,req));
  payload.workspace.row.provisional=true;
  assert.equal(readRotation(payload,req).map.ABB.momentum,72.6);
});

test('compact numerical tracks and distance-free location are ledger-only',()=>{
  const s=js('stocks.js'), cols=s.split('function colDefs(')[1].split('function pdPts(')[0];
  for(const key of ['price','oc','oi','rs5','rs20']){
    const line=cols.split('\n').find(x=>x.includes("key: '"+key+"'"));
    assert.match(line,/w: 6[0-8], fixed: true/);
  }
  assert.match(cols,/key: 'loc'.*w: 76, max: 90/);
  assert.match(s,/const locCell = \(m,a\)=>pdLoc\(m,a,\{compact:true\}\)/);
  assert.match(s,/mp-num-head/);
  assert.match(s,/mp-cat-head/);
});
