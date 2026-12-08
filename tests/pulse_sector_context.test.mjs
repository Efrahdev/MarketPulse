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
const stockReading = { momentum:0, rs5_pct:-1.25, rs20_pct:4.5, bucket:'emerging', label:'emerging_recovery', sector:'Financial Services' };
function payload(session, provisional, groups=[group], stocks={ ' ICICIBANK ':stockReading }) {
  return {clock:{as_of:session+'T14:00:00+05:30'},workspace:{row:{session,provisional},groups:{sector:groups,industry:[industry]},stocks}};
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

test('Pulse uses one context with stock and sector readings from the same published payload',()=>{
  const result=context();
  assert.equal(result.stock('icicibank'),stockReading);
  assert.equal(result.stock('ICICIBANK').momentum,0);
  assert.equal(result.stock('ICICIBANK').rs5_pct,-1.25);
  assert.equal(result.stock('ICICIBANK').rs20_pct,4.5);
  assert.equal(result.stock('UNKNOWN'),null);
  assert.equal(context({first:payload(date,true,[group],{'ICICIBANK':stockReading,'icicibank':{momentum:90}})}).stock('ICICIBANK'),null);
  assert.equal(context({first:payload(date,true,[group],[])}).stock('ICICIBANK'),null);
  const oldStock={...stockReading,momentum:17};
  assert.equal(context({index:0,fallback:payload('2026-12-07',false,[group],{ICICIBANK:oldStock})}).stock('ICICIBANK'),oldStock);
  assert.equal(context({first:payload('2026-12-09',true),fallback:payload('2026-12-07',false,[group],{})}).stock('ICICIBANK'),null);
  const pulse=js('pulse.js'), oi=js('oi.js');
  assert.equal((pulse.match(/sectorRotationContext\(\)/g)||[]).length,1);
  assert.match(pulse,/sectorMovers\(a, rt\)\),\s*pulsePatterns\(later, rt\)/);
  assert.match(oi,/rotation\?\.stock\(m\.sym\)/);
  assert.doesNotMatch(oi,/\/api\/rotation\//);
});
test('all three buildup panels have four published Rotation columns and retain existing evidence',()=>{
  const oi=js('oi.js'), rot=js('rotation.js');
  const layouts=new Function(slice(oi,'export const PULSE_PATTERN_AREAS','export function pulsePatterns').replaceAll('export const','const')+';return pulsePatternLayout;')();
  for(const id of ['conv','steady','shock']){
    const keys=layouts(id);
    const net = keys.indexOf('net');
    assert.deepEqual(keys.slice(net+1,net+5),['mom','stage','rs5','rs20']);
    assert.deepEqual(keys.slice(net+5),id==='conv'?['doi','rvol']:id==='shock'?['loc','pkoi','rvol']:['loc','rvol']);
    assert.ok(!keys.includes('ov')&&!keys.includes('lat')&&!keys.includes('price')&&!keys.includes('last'));
    assert.ok(keys.includes('ch')&&keys.includes('rvol')&&keys.includes('net'));
  }
  assert.ok(layouts('conv').includes('ev')&&layouts('conv').includes('doi'));
  assert.ok(layouts('shock').includes('pkoi'));
  const classification=new Function(
    slice(rot,'export const BUCKET =','const REASON =').replaceAll('export const','const')+
    slice(oi,'function rotationStage','// Archival ledger:')+';return rotationStage;')();
  assert.equal(classification(stockReading),'Emerging recovery');
  assert.equal(classification({bucket:'leadership',label:'established_leadership'}),'Established leadership');
  assert.equal(classification({bucket:'fading'}),'Fading');
  assert.equal(classification({momentum:90}),null);
  assert.equal(classification({bucket:'__proto__'}),null);
  assert.match(oi,/r\.rt\?\.momentum/);
  assert.match(oi,/r\.rt\?\.\[field \+ '_pct'\]/);
});
test('Pulse price and OI share one stacked session column and candle cursor',()=>{
  const oi=js('oi.js'), css=read('app.css');
  assert.match(oi,/class: 'oc-session-pair' \}, bars, price/);
  assert.match(oi,/pair\.style\.setProperty\('--candle-x'/);
  assert.match(oi,/ch:'324px'/);
  assert.match(oi,/eventCells\(m, kind, a, onPulse \? tf : null\)/);
  assert.match(css,/grid-template-rows:30px 24px/);
  assert.match(css,/\.oc-session-pair\.tracking::after/);
  assert.match(css,/\.oc-pulse \.oc-v \{ font:600 14px\/1\.15 var\(--I\)/);
});
test('shaded price chart breaks at missing candles and hover reports actual cash prices',()=>{
  const c=js('charts.js');
  const source=[c.split('\n').find(l=>l.startsWith('const P =')),
    slice(c,'function areaPath(','/** Area and line'),
    slice(c,'function lineOf(','/** One OI'),
    c.split('\n').find(l=>l.startsWith('const lastPt =')),
    slice(c,'export function sessionPriceChart(','/** OI–price divergence')].join('\n');
  let tooltip=null,svg;
  function node(tag,attrs={}){
    return {tag,attrs:{...attrs},children:[],events:{},append(x){this.children.push(x)},
      setAttribute(k,v){this.attrs[k]=v},addEventListener(k,fn){this.events[k]=fn},
      getBoundingClientRect(){return {left:10,width:180}}};
  }
  const s=(tag,attrs,p)=>{const n=node(tag,attrs);if(p)p.append(n);return n};
  const tip={show(e,t,rows){tooltip={t,rows}},hide(){tooltip=null}};
  const chart=new Function('widthOf','isNum','svgEl','s','v','text','clamp','tip','hhmm','fmtPx',
    source+';return sessionPriceChart;')(()=>180,isNum,(w,h,a)=>node('svg',{...a,width:w,height:h}),
      s,x=>'var(--'+x+')',()=>{},(x,a,b)=>Math.max(a,Math.min(b,x)),tip,
      x=>Math.floor(x/60)+':'+String(x%60).padStart(2,'0'),x=>x.toFixed(2)+'%');
  chart({replaceChildren(x){svg=x}},{prices:[100,101,null,104,102],openPrice:100,open:555,close:930,tf:15});
  assert.equal(svg.children.filter(n=>n.tag==='path'&&n.attrs.style.includes('pulse-price-fill')).length,2);
  const hit=svg.children.at(-1), cursor=svg.children.find(n=>n.tag==='line'&&n.attrs.visibility==='hidden'),
    dot=svg.children.find(n=>n.tag==='circle'&&n.attrs.visibility==='hidden');
  hit.events.pointermove({clientX:136});
  assert.equal(tooltip.rows[0].value,'104.00');
  assert.equal(tooltip.rows[1].value,'4.00%');
  assert.equal(dot.attrs.visibility,'visible');
  hit.events.pointermove({clientX:100});
  assert.equal(tooltip.rows[0].value,'Unavailable');
  assert.equal(dot.attrs.visibility,'hidden');
  hit.events.pointerleave();
  assert.equal(cursor.attrs.visibility,'hidden');
  assert.equal(tooltip,null);
});

test('compact Pulse rows keep capsules on one line and preserve aligned chart heights',()=>{
  const oi=js('oi.js'), css=read('app.css'), charts=js('charts.js');
  assert.match(oi,/class: 'oc-caps' \}, sector, industry/);
  assert.match(css,/\.oc-pulse \.oc-caps \{ display:flex; flex-wrap:nowrap/);
  assert.match(css,/\.oc-pulse \.oc-row \{ min-height:70px; border-radius:0/);
  assert.match(oi,/height: onPulse \? 30 : 32/);
  assert.match(oi,/tf, height: 24 \}\)/);
  assert.match(charts,/tf, height = 36 \}\)/);
  assert.match(charts,/W = widthOf\(el, 160, 1\), H = height/);
});

test('desktop archival grids preserve the Rotation column order and shared header geometry',()=>{
  const oi=js('oi.js'), css=read('app.css');
  const {areas,tracks}=new Function(slice(oi,'export const PULSE_PATTERN_AREAS','export function pulsePatternLayout').replaceAll('export const','const')+';return {areas:PULSE_PATTERN_AREAS,tracks:PULSE_TRACKS};')();
  for(const id of ['conv','steady','shock']){
    const a=areas[id];
    assert.equal(a.length,new Set(a).size);
    assert.deepEqual(a.slice(4,9),['net','mom','stage','rs5','rs20']);
    assert.deepEqual(a.slice(-2),['rvol','chev']);
    assert.equal(tracks.ch,'324px');
    assert.ok(a.every(k=>k in tracks));
  }
  assert.equal(areas.conv.at(-3),'doi');
  assert.equal(areas.shock.at(-3),'pkoi');
  assert.equal(areas.steady.at(-3),'loc');
  assert.match(oi,/onPulse \? pulsePatternTracks\(id\)/);
  assert.match(css,/\.oc-pulse \.oc-cols,\.oc-pulse \.oc-row \{ display:grid; grid-template-columns:var\(--occ\)/);
  assert.match(css,/\.oc-pulse \.oc-sh,\.oc-pulse \.oc-sh\.r \{[^}]*justify-content:center; text-align:center/);
  assert.match(css,/\.oc-pulse \.oc-row > \*,\.oc-pulse \.oc-row > \.r \{ justify-self:stretch; text-align:center/);
  assert.match(css,/\.oc-pulse \.oc-rot,\.oc-pulse \.oc-rot\.r,\.oc-pulse \.oc-row \.oc-peak \{[^}]*align-items:center/);
});
test('verbose Pulse notes are accessible in click popovers rather than dashboard rows',()=>{
  const pulse=js('pulse.js'), oi=js('oi.js'), util=js('util.js');
  assert.doesNotMatch(pulse,/class: 'mv-rt-clock'|class: 'mv-f'/);
  assert.doesNotMatch(oi,/class: 'oc-rotation-clock'/);
  assert.match(pulse,/pulseInfo\('pulse-sector-info'/);
  assert.match(oi,/pulseInfo\(id === order\[0\] \? 'pulse-buildup-info'/);
  assert.match(util,/popovertarget: id/);
  assert.match(util,/popover: 'auto'/);
});

test('archival reference widths reserve a slightly narrower identity and a 20% wider chart',()=>{
  const oi=js('oi.js'), css=read('app.css');
  const {areas,tracks,make,min}=new Function(slice(oi,'export const PULSE_PATTERN_AREAS','export function pulsePatternLayout').replaceAll('export const','const')+';return {areas:PULSE_PATTERN_AREAS,tracks:PULSE_TRACKS,make:pulsePatternTracks,min:pulsePatternMinWidth};')();
  assert.equal(tracks.stk,'minmax(165px,1.25fr)');
  assert.equal(tracks.ch,'324px');
  for(const id of ['conv','steady','shock']){
    assert.equal(make(id),areas[id].map(k=>tracks[k]).join(' '));
    assert.equal(min(id),48+areas[id].reduce((n,k)=>n+parseFloat(tracks[k].replace('minmax(','')),0));
  }
  assert.equal((parseFloat(tracks.ch)-12)/(272-12),1.2);
  assert.match(css,/--ledger-display:var\(--IT\); --ledger-sans:var\(--I\); --ledger-mono:var\(--I\)/);
  assert.doesNotMatch(oi,/fonts\.googleapis\.com/);
  assert.match(css,/\.oc-pulse \.oc-caps \.cap \{ height:20px; line-height:20px; font-size:11\.5px; \}/);
  const block=slice(css,'.oc.oc-pulse {','/* The explanatory text stays available');
  assert.doesNotMatch(block,/--(?:up|down|oiadd|oired|amber|surface):/);
  assert.match(oi,/capsule\(r\.m, 'sector', a\), industry = capsule\(r\.m, 'industry', a\)/);
  assert.ok(['ev','peak','oc','net','mom','stage','rs5','rs20','loc','doi','pkoi','rvol'].every(k=>tracks[k].startsWith('minmax(')));
  assert.match(css,/\.oc-pulse \.oc-ledger-scroll \{ width:100%; overflow-x:auto/);
});
test('archival filters use published row values, preserve missing values and do not simulate records',()=>{
  const oi=js('oi.js'),core=js('core.js');
  const type=slice(core,'export function buildType(','export function signal(');
  const match=new Function('isNum','code',type+slice(oi,'function pulseMatch(','export function pulsePatterns')+';return pulseMatch;')(isNum,x=>x==='Financial Services'?'FINA':'');
  const r={m:{sym:'ICICIBANK',desc:'ICICI Bank',sector:'Financial Services',industry:'Private Banks'},oc:2,oi:5,N:25,k:14,rt:{bucket:'emerging'}};
  assert.ok(match(r,'long','private banks'));
  assert.ok(match(r,'all','FINA'));
  assert.ok(match(r,'high-ev'));
  assert.ok(match(r,'rot'));
  assert.ok(!match(r,'short'));
  assert.ok(!match({...r,oi:null},'long'));
  assert.ok(!match({...r,oc:0},'long'));
  assert.ok(!match({...r,N:0},'high-ev'));
  assert.ok(!match({...r,rt:null},'rot'));
  assert.ok(match({...r,oc:-1},'short'));
  assert.doesNotMatch(oi,/mulberry32|SIGNATURE_8|generateCandles/);
  assert.match(oi,/Math\.log1p\(r\.rv\)\/Math\.log1p\(maxRV\)/);
});
