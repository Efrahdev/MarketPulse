import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../src/market_pulse/web/static/legacy');
const read = name => fs.readFileSync(path.join(root, name), 'utf8');
const js = name => read('js/' + name);
const slice = (source, start, end) => {
  const a = source.indexOf(start), b = source.indexOf(end, a);
  assert.ok(a >= 0 && b > a, 'expected function boundaries');
  return source.slice(a, b).replace('export function', 'function');
};
const stock = await import('data:text/javascript;base64,' + Buffer.from(js('stockfilters.js')).toString('base64'));
const isNum = x => typeof x === 'number' && Number.isFinite(x);
const slots = new Function('isNum', slice(js('charts.js'), 'export function sessionPriceSlots', '/** Pure cash-price trace') + ';return sessionPriceSlots;')(isNum);
const makeContext = new Function('RD','RA','winPicks','state','listen','load','rotationQuery','tShort','sectorContextVisible','cache','sectorRetryTimer',
  slice(js('rotation.js'), 'export function sectorRotationContext()', '// ---------------------------------------------------------------- the prototype') + ';return sectorRotationContext;');

const date = '2026-12-08';
const group = { id:'sector:bank', name:' Financial Services ', E:78, E_pre:66, M:0, M_pre:4, state:'emerging' };
const industry = { parent_id:group.id, name:'Banks', M:33 };
function payload(session, provisional, groups=[group]) {
  return {clock:{as_of:session+'T14:00:00+05:30'},workspace:{row:{session,provisional},groups:{sector:groups,industry:[industry]}}};
}
const current=payload(date,true), prior=payload('2026-12-07',false);
function context({follow=true,index=1,picks=null,eod=false,forming=false,lastCandles=25,first=current,fallback=prior}={}) {
  const day={date,T:2,open:555,close:930,scans:[{candles:2,tf:15},{candles:lastCandles,tf:15,eod,forming}]};
  return makeContext(()=>day,()=>index,()=>picks,{meta:{today_ist:date},follow},()=>{},
    url=>({data:url.includes('date=2026-12-07')?fallback:first}),stock.rotationQuery,x=>x?.slice(11,16),()=>true,new Map(),null)();
}

test('price slots preserve missing candles, other timeframes and future cutoffs',()=>{
  const scans=[{tf:15,candles:1},{tf:15,candles:2},{tf:5,candles:3},{tf:15,candles:4},{tf:15,candles:5},{tf:15,candles:6},{tf:15,candles:7}];
  assert.deepEqual(slots(scans,[100,102,999,103,null,106,110],[true,false,true,true,true,true,true],5,15,7),
    [100,null,null,103,null,106,null]);
  assert.deepEqual(slots(scans,[],[],5,15,7),Array(7).fill(null));
});
test('latest Rotation preserves zero scores and parent-qualified industry names',()=>{
  const result=context();
  assert.equal(result.sector('financial services').M,0);
  assert.equal(result.industry('Financial Services','banks'),industry);
  assert.equal(result.industry('Other','Banks'),null);
});
test('earlier and picked candles use labelled prior completed context',()=>{
  assert.match(context({index:0}).label,/prior-session context/);
  assert.match(context({picks:[1],lastCandles:15}).label,/prior-session context/);
});
test('forming close and future-session payloads cannot leak completed values',()=>{
  assert.match(context({forming:true,first:payload(date,false)}).label,/prior-session context/);
  assert.match(context({first:payload('2026-12-09',true)}).label,/prior-session context/);
  assert.match(context({eod:true,first:payload(date,false)}).label,/completed session/);
});
test('ambiguous sector identities are not guessed',()=>{
  assert.equal(context({first:payload(date,true,[group,{...group,id:'other'}])}).sector('financial services'),null);
});
test('Pulse renders price tracks on all three panels, no redundant Recent column, and real Rotation columns',()=>{
  const oi=js('oi.js'), pulse=js('pulse.js'), css=read('app.css');
  assert.match(oi,/conv: \['stk', 'ch', 'ev',/);
  assert.match(oi,/\['conv', 'steady', 'shock'\], true/);
  assert.match(oi,/sessionPriceSlots\(d\.scans, r\.m\.m\.close, r\.m\.pres, a, tf, r\.ev\.K\)/);
  assert.match(pulse,/text: 'Emergence' \}\), h\('span', \{ text: 'Momentum'/);
  assert.match(css,/\.view-pulse \.ptop\.solo \{ grid-template-columns: repeat\(2,minmax\(0,1fr\)\)/);
});
