// Run with: node --test tests/test_rotation_daylight.mjs
// Evaluate the production pure functions with a minimal state/DOM adapter.
// This is not a substitute for a real browser integration test.
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import assert from 'node:assert/strict';
const js=readFileSync(new URL('../src/market_pulse/web/static/legacy/js/rotation.js',import.meta.url),'utf8').replace(/^import .*;$/gm,'').replace(/^export /gm,'');
const setup=()=>new Function(`
const state={tab:'rotation',dayKey:'',rv:{lvl:'sector',clk:'auto',view:'radar'}},
store={get:()=>({}),set:()=>{}},hooks={render:()=>{}},
isNum=x=>typeof x==='number'&&Number.isFinite(x),
h=(tag,attrs,...children)=>({tag,attrs,children}),v=x=>x;
`+js+`
return {state,orbitalQuadrant,radarSvg,replayDate,q,replay,rvState,replayControls,replayMove,syncReplay,stopReplay,candidateMini};`)();
const group=(id,x,y,trail=[])=>({id,name:id,x,y,rs5:1,n_eff:4,breadth:65,breadth_change_5:20,E:70,M:60,P:50,state:'neutral',thin:false,x_pre:x-1,y_pre:y,trail});
test('geometric quadrants independent of confirmed engine state; thin/null not plotted',()=>{
  const x=setup();
  for(const [a,b,q] of [[1,1,'leading'],[-1,1,'improving'],[1,-1,'weakening'],[-1,-1,'lagging']])assert.equal(x.orbitalQuadrant(group('a',a,b)),q);
  assert.equal(x.orbitalQuadrant({...group('a',0,0),thin:true}),'unmeasured');
  assert.equal(x.orbitalQuadrant(group('a',null,0)),'unmeasured');
});
test('radar clips outliers, avoids gaps, and filters by quadrant',()=>{
  const x=setup(),a=group('A',1,1,[['2026-12-01',-2,-1],null,['2026-12-03',0,0]]),
    b=group('B',-1,1),e={...group('E',0,0),thin:true},pinned=group('OUT',9,1);
  const range={x:5,y:3},svg=x.radarSvg([a,b,e,pinned],a,range);
  assert.equal(svg.hidden,1);assert.equal(svg.pinned,1);
  assert.ok(!svg.html.includes('NaN'));assert.ok(svg.html.includes('data-group="A"'));
  assert.ok(!svg.html.includes('data-group="E"'));assert.ok(!svg.html.includes('2026-12-01'));
  x.rvState().orbFilter='improving';
  const filtered=x.radarSvg([a,b,e],null,range);
  assert.ok(filtered.html.includes('data-group="B"'));assert.ok(!filtered.html.includes('data-group="A"'));
});
test('replay uses actual session dates and never the intraday clock for history',()=>{
  const x=setup();x.syncReplay();x.replay.dates=['2026-12-01','2026-12-02','2026-12-03'];x.replay.index=1;
  assert.equal(x.q('intraday'),'clock=daily&date=2026-12-02');
  x.state.tab='sectors';assert.equal(x.q('intraday'),'clock=intraday');
  x.state.tab='rotation';x.replayMove(2);assert.equal(x.q('intraday'),'clock=intraday');x.stopReplay();
});
test('candidate mini chart retains null gaps and omits unmeasured terminal marker',()=>{
  const x=setup(),w={candidates:{paths:{A:[['2026-12-01',-1,2],['2026-12-02',null,null],['2026-12-03',3,1]],B:[['2026-12-01',2,1],['2026-12-02',null,null]]}}};
  const a=x.candidateMini('A',w).attrs.html,b=x.candidateMini('B',w).attrs.html;
  assert.ok(a.includes('<circle'));assert.ok(!a.includes('<line'));assert.ok(!b.includes('<circle'));assert.ok(!a.includes('NaN'));
  assert.equal(x.candidateMini('MISSING',w),null);
});
