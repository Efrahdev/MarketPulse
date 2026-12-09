// Run with: node --test tests/test_rotation_ledger.mjs
import {readFileSync} from 'node:fs';
import {test} from 'node:test';
import assert from 'node:assert/strict';
const source=readFileSync(new URL('../src/market_pulse/web/static/legacy/js/rotation.js',import.meta.url),'utf8').replace(/^import .*;$/gm,'').replace(/^export /gm,'');
const t=new Function("const isNum=x=>typeof x==='number'&&Number.isFinite(x);"+source+"\nreturn {ledgerRanked,ledgerMeasured,ledgerMean,ledgerDiff,ledgerHeat};")();
test('valid zero is not missing; historical thin cells are withheld',()=>{
  const row={breadth:[0,50,null],thin:[false,true,false]};
  assert.equal(t.ledgerMeasured(row,0),0);
  assert.equal(t.ledgerMeasured(row,1),null);
  assert.equal(t.ledgerMeasured(row,2),null);
  assert.equal(t.ledgerMeasured(undefined,0),null);
});
test('mean and velocity do not invent missing data',()=>{
  assert.equal(t.ledgerMean([0,100,null]),50);
  assert.equal(t.ledgerMean([null]),null);
  assert.equal(t.ledgerDiff(0,50),-50);
  assert.equal(t.ledgerDiff(50,null),null);
  assert.equal(t.ledgerDiff(50.1,50),.1);
});
test('velocity thresholds are exact',()=>{
  for(const [n,col] of [[-35,'#BD3131'],[-15,'#D66B6B'],[0,'#EFECE4'],[15,'#389671'],[35,'#0D7A52']])
    assert.equal(t.ledgerHeat(n,true)[1],col);
});
test('rank ordering is deterministic and thin groups sort last',()=>{
  assert.equal(t.ledgerRanked([{id:'b',name:'B',E:80},{id:'a',name:'A',E:80},{id:'c',name:'C',E:99,thin:true}]).map(x=>x.id).join(''),'abc');
});
