import test from 'node:test';
import assert from 'node:assert/strict';
import {slotPixel,lineSegments} from '../src/market_pulse/web/static/legacy/js/precision-pulse.js';
test('25 candle centres share one projection',()=>{const w=420,open=555,close=930,tf=15;assert.ok(Math.abs(slotPixel(open,open,close,w,tf)-(36+(w-68)/50))<1e-9);assert.ok(Math.abs(slotPixel(open+24*tf,open,close,w,tf)-(w-32-(w-68)/50))<1e-9);});
test('missing or non-adjacent observations break curves',()=>{assert.deepEqual(lineSegments([[0,1],null,[2,3],[3,4]],[0,15,30,60],15),[[[0,1]],[[2,3]],[[3,4]]]);});
