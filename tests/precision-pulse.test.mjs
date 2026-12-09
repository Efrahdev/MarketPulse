import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
const source=fs.readFileSync(new URL('../src/market_pulse/web/static/legacy/js/precision-pulse.js',import.meta.url),'utf8');
const math=source.slice(source.indexOf('export function slotPixel'),source.indexOf('export function precisionPulse')).replaceAll('export function','function');
const {slotPixel,lineSegments}=new Function('const PL=36,PR=32;'+math+';return {slotPixel,lineSegments}')();
test('25 candle centres share one projection',()=>{const w=420,open=555,close=930,tf=15;assert.ok(Math.abs(slotPixel(open,open,close,w,tf)-(36+(w-68)/50))<1e-9);assert.ok(Math.abs(slotPixel(open+24*tf,open,close,w,tf)-(w-32-(w-68)/50))<1e-9);});
test('missing or non-adjacent observations break curves',()=>{assert.deepEqual(lineSegments([[0,1],null,[2,3],[3,4]],[0,15,30,60],15),[[[0,1]],[[2,3]],[[3,4]]]);});

const ruler=fs.readFileSync(new URL('../src/market_pulse/web/static/legacy/js/participation-ruler.js',import.meta.url),'utf8');
const sourceRuler=ruler.slice(ruler.indexOf('const UI='),ruler.indexOf('function pass('));
function model(scanTime='09:45',history=[]){
 const isNum=x=>typeof x==='number'&&Number.isFinite(x),state={scope:'fo',dayKey:'live|2026-12-09',oi:{}};
 const stocks=[
 {sym:'A',sector:'IT',klass:'stock',pres:[true,true],d:{add_new:[1,0],red_new:[0,1],add_k:[1,1],red_k:[0,1],ev_den:[1,2]},m:{oi_added_pct:[200,20],oi_reduced_pct:[20,200],price_pct:[.1,-.2],oi_pct:[1,-1]}},
 {sym:'B',sector:'IT',klass:'stock',pres:[true,true],d:{add_new:[null,null],red_new:[null,null],add_k:[null,null],red_k:[null,null],ev_den:[0,0]},m:{price_pct:[0,0]}}];
 const day={date:'2026-12-09',stocks,stockBy:Object.fromEntries(stocks.map(x=>[x.sym,x])),scans:[{time:'09:30',label:'09:15',range:'09:15–09:30'},{time:'09:45',label:'09:30',range:'09:30–09:45'}],layout:{sectors:[{sector:'IT',map_n:2}]}};
 const run={ready:true,history,live:{as_of:day.date,scan_time:scanTime,steady:[{symbol:'A',usable_candles:2,strong:true,score:95}],roll_window:false}};
 return new Function('state','D','RD','RA','cfg','code','inScope','present','evCount','evRead','windowLabel','val','isNum','sessionLiveRun','buildupScores',sourceRuler+';return datasets;')(
 state,()=>day,()=>day,()=>1,()=>({pulse_steady_min_score:80}),x=>x,()=>true,a=>stocks.filter(m=>m.pres[a]),(m,k,a)=>m.d[k+'_new'][a],(m,k,a)=>m.m[k==='add'?'oi_added_pct':'oi_reduced_pct']?.[a],()=>'09:30–09:45',(m,k,t)=>m.m[k]?.[t]??null,isNum,()=>run,()=>new Map());
}
test('historical preview uses earlier event, not selected candle',()=>{const d=model();assert.equal(d(1,0).unusual[0].added[0].sym,'A');assert.equal(d(1,0).unusual[0].redN,0);assert.equal(d(1,null).unusual[0].redN,1);});
test('missing readings remain unavailable, not silent',()=>{const sec=model()(1,0).unusual[0];assert.equal(sec.unknownN,1);assert.equal(sec.silentN,0);});
test('historical preview rejects future steady strategy runs',()=>{const d=model();assert.equal(d(1,0).available,false);assert.equal(d(1,0).steady[0].activeN,0);assert.equal(d(1,null).available,true);assert.equal(d(1,null).steady[0].addN,1);});
test('capture time is not confused with next candle start',()=>{const d=model('09:30');assert.equal(d(1,0).available,true);});

test('historical steady uses exact earlier score, never end-of-day score',()=>{const early={as_of:'2026-12-09',scan_time:'09:30',roll_window:false,steady:[{symbol:'A',usable_candles:1,strong:true,score:81}]};const d=model('09:45',[early]);assert.equal(d(1,0).steady[0].added[0].score,81);assert.equal(d(1,null).steady[0].added[0].score,95);});
test('unavailable historical steady is not zero percent',()=>{assert.equal(model()(1,0).steady[0].pct,null);});
