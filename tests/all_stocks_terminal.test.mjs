import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'../src/market_pulse/web/static/legacy');
const js=f=>fs.readFileSync(path.join(root,'js',f),'utf8');
const mod=await import('data:text/javascript;base64,'+Buffer.from(js('stockfilters.js')).toString('base64'));
const {matchesRanges,parseRange,rotationQuery,readRotation,virtualRange,oiPulseState,oiPulsePaths}=mod;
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
  assert.match(s,/w: 184, fr: 2\.8/);
  assert.match(s,/w: 154, fr: 1\.75/);
});
test('canonical route and list-only renderer wiring',()=>{
  assert.match(js('core.js'),/openTab\('stock', \{ sym: key \}\)/);
  assert.match(js('links.js'),/tab === 'stocks' && q.get\('sym'\) \? 'stock'/);
  const render=js('stocks.js').split('export function renderStocks(')[1].split('export function renderStockPage(')[0];
  assert.doesNotMatch(render,/detailCard\(/);
  assert.match(js('app.js'),/stock: renderStockPage/);
});
test('OI squares use theme-specific direction and opacity tokens',()=>{
  const css=fs.readFileSync(path.join(root,'app.css'),'utf8');
  assert.match(css,/\.mp-light \.mp-terminal \{[^}]*--mp-positive:/);
  assert.match(css,/\.mp-dark \.mp-terminal \{[^}]*--mp-positive:/);
  assert.match(css,/\.mp-oi-add \{ --mp-swatch:var\(--mp-positive\); --mp-opacity:1/);
  assert.match(css,/\.mp-oi-red \{ --mp-swatch:var\(--mp-oi-negative\); --mp-opacity:1/);
  assert.match(css,/\.mp-oi-add-soft \{ --mp-swatch:var\(--mp-positive\); --mp-opacity:var\(--mp-oi-soft\)/);
  assert.match(css,/\.mp-oi-red-soft \{ --mp-swatch:var\(--mp-oi-negative\); --mp-opacity:var\(--mp-oi-soft\)/);
  assert.match(css,/\.mp-oi-plot \.mp-oi-missing \{ fill:none; stroke:var\(--mp-missing\)/);
  assert.match(js('stocks.js'),/preserveAspectRatio:'xMinYMid meet'/);
});
test('OI direction and strict threshold classification are not price signals',()=>{
  assert.equal(oiPulseState(101,0,100),'add');
  assert.equal(oiPulseState(0,101,100),'red');
  assert.equal(oiPulseState(100,0,100),'add-soft');
  assert.equal(oiPulseState(0,100,100),'red-soft');
  assert.equal(oiPulseState(10,0,100),'add-soft');
  assert.equal(oiPulseState(0,10,100),'red-soft');
  assert.equal(oiPulseState(0,0,100),'flat');
  assert.equal(oiPulseState(null,null,100),'missing');
  assert.equal(oiPulseState(0,null,100),'missing');
  assert.equal(oiPulseState(null,0,100),'missing');
  assert.equal(oiPulseState(NaN,Infinity,100),'missing');
  assert.equal(oiPulseState(200,0,100,false),'future');
});
test('square path geometry preserves one equal-sized glyph per candle',()=>{
  const paths=oiPulsePaths(['add','red-soft','missing','add','future']);
  assert.equal(paths.add,'M1 1h8v8h-8ZM31 1h8v8h-8Z');
  assert.equal(paths['red-soft'],'M11 1h8v8h-8Z');
  assert.equal(paths.missing,'M21 1h8v8h-8Z');
  assert.equal(paths.future,'M41 1h8v8h-8Z');
  assert.equal(Object.values(paths).join('').split('Z').length-1,5);
});
test('mobile view changes virtual row height and keeps all metrics available',()=>{
  const s=js('stocks.js'),css=fs.readFileSync(path.join(root,'app.css'),'utf8');
  assert.match(s,/compactLedger=\(\)=>matchMedia\('\(max-width:760px\)'\)/);
  assert.match(s,/side==='all'\?180:214/);
  assert.match(s,/aria-label':'Mobile sort metric'/);
  assert.match(css,/grid-template-columns:repeat\(4,minmax\(0,1fr\)\)!important/);
  assert.match(css,/content:attr\(data-label\)/);
  assert.equal(virtualRange(218,0,540,180,2).end,5);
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
    assert.match(line,/w: (64|66|68|70), fr:/);
  }
  assert.match(cols,/key: 'loc'.*w: 76, fr: \.85/);
  assert.match(s,/const locCell = \(m,a\)=>pdLoc\(m,a,\{compact:true\}\)/);
  assert.match(s,/mp-num-head/);
  assert.match(s,/mp-cat-head/);
});

test('all tracks share width, pulse is uncapped horizontally and O-to-C is plain text',()=>{
  const s=js('stocks.js'),css=fs.readFileSync(path.join(root,'app.css'),'utf8');
  const cols=s.split('function colDefs(')[1].split('function pdPts(')[0];
  assert.doesNotMatch(cols,/fixed: true|max: /);
  assert.match(s,/minmax\(\$\{c.w\}px, \$\{c.fr\}fr\)/);
  assert.doesNotMatch(s,/maxWidth:total\*11/);
  assert.match(s,/class:'r b mp-oc '/);
  assert.match(css,/--mp-value-size:var\(--mp-stock-value-size\)/);
  assert.match(css,/--mp-stock-value-size:clamp\(13px,\.86vw,16px\)/);
});
test('final refinements preserve numeric and sector typography and place clocks before export',()=>{
  const s=js('stocks.js'),css=fs.readFileSync(path.join(root,'app.css'),'utf8');
  assert.doesNotMatch(s,/class:'mp-terminal-title'/);
  assert.match(s,/render:redrawStocks\}\),clocks,exp,mobileSort/);
  assert.match(css,/--mp-symbol-size:calc\(var\(--mp-value-size\) - 1px\)/);
  assert.match(css,/--mp-location-size:calc\(var\(--mp-value-size\) - 1px\)/);
  assert.match(css,/\.mp-terminal \.sym-cell \.sub \{[^}]*font:450 var\(--mp-secondary-size\)/);
  assert.match(css,/--mp-value-size:var\(--mp-stock-value-size\)/);
  assert.match(css,/--mp-stock-value-size:clamp\(13px,\.86vw,16px\)/);
});
test('OI pulse contains only squares and day rows use white inset depth',()=>{
  const s=js('stocks.js'),css=fs.readFileSync(path.join(root,'app.css'),'utf8');
  const pulse=s.split('function oiDayCell(')[1].split('function pulseLegend(')[0];
  assert.doesNotMatch(pulse,/oid-s|oid-n|oid-tag|pat_steady|add_k|red_k/);
  assert.match(pulse,/return h\('span',\{class:'oid',title:[^}]+\},svg\)/);
  assert.match(css,/\.mp-light \.mp-terminal \{ --mp-row:#ffffff; --mp-row-alt:#ffffff;/);
  assert.match(css,/\.mp-light \.mp-terminal \.st-row \{ background:#ffffff; box-shadow:inset/);
});

test('stock-card Rotation header labels group values and retains the stock bucket',()=>{
  const s=js('stocks.js'),css=fs.readFileSync(path.join(root,'stockcard.css'),'utf8');
  assert.match(s,/import \{ bucketCapsule, compactIntelTiles \}/);
  assert.match(s,/bucketCapsule\(m\.sym\)/);
  assert.match(s,/class: 'sc2-group-stamp'/);
  assert.match(s,/text: 'State'/);
  assert.match(s,/metric\(group\?\.E, 'Emergence score', 'E'\)/);
  assert.match(s,/metric\(group\?\.M, 'Momentum score', 'M'\)/);
  assert.match(s,/metric\(group\?\.x, '20-session relative strength', 'RS20', true\)/);
  assert.match(s,/metric\(group\?\.rs5, '5-session relative strength', 'RS5', true\)/);
  assert.match(css,/\.sc2-group-level,\.sc2-group-label/);
  assert.match(css,/\.sc2-group-stamp/);
  assert.match(css,/@container \(max-width:620px\)/);
});

test('Rotation workspace snapshot preserves sector and industry rows from one generation',()=>{
  const groups={
    sector:[{id:'sector:it',name:'IT',parent_id:null,state:'accelerating',E:70,M:66,x:3.2,rs5:1.4}],
    industry:[{id:'industry:software',name:'Software',parent_id:'sector:it',state:'emerging',E:64,M:58,x:2.1,rs5:1.1}]
  };
  const req={cutoff:'2026-12-10',clock:'daily',atClose:true,date:'2026-12-10'};
  const payload={workspace:{row:{session:'2026-12-10',provisional:false},stocks:{TCS:{momentum:75}},groups}};
  const snapshot=readRotation(payload,req);
  assert.deepEqual(snapshot.groups,groups);
  assert.equal(snapshot.map.TCS.momentum,75);
});

test('missing Rotation group arrays stay empty and are never inferred',()=>{
  const req={cutoff:'2026-12-10',clock:'daily',atClose:true,date:'2026-12-10'};
  const payload={workspace:{row:{session:'2026-12-10',provisional:false},stocks:{TCS:{momentum:75}}}};
  const snapshot=readRotation(payload,req);
  assert.deepEqual(snapshot.groups,{sector:[],industry:[]});
});

test('high-fidelity card has the exact six-tile order and separate navigation',()=>{
  const s=js('stocks.js');
  const component=s.slice(s.indexOf('function detailCard('),s.indexOf('const ROT ='));
  const tiles=component.slice(component.indexOf('const tiles ='),component.indexOf('tiles.push(stTile)'));
  const positions=["text: 'Price'","intel.quality","text: 'Net OI'","intel.momentum","intel.relative","text: 'Steady build-up'"].map(fragment=>tiles.indexOf(fragment));
  assert.ok(positions.every((index,i)=>index>=0&&(i===0||index>positions[i-1])));
  assert.match(component,/sc2-l.*sc2-tiles.*k-m/);
  assert.match(component,/sc2-r.*day, dlvC, pxC/);
  assert.match(component,/class: 'sc2-frame'.*card, warn/);
  assert.match(component,/dailyPair\(dBox, dHead, daily, \{ \.\.\.pref, oic: oicD, compact: true \}\)/);
  assert.match(js('stockintel.js'),/spark\(\(x\.momentum_history \|\| \[\]\)\.slice\(-8\), x\.provisional, true\)/);
});
