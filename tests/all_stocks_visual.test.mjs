import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
// All Stocks visual layer (legacy/all-stocks.css): presentation only, scoped, and inside the browser gate's limits.
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'../src/market_pulse/web/static/legacy');
const css=fs.readFileSync(path.join(root,'all-stocks.css'),'utf8');
const html=fs.readFileSync(path.join(root,'index.html'),'utf8');
const rules=css.replace(/\/\*[\s\S]*?\*\//g,'');
const block=sel=>{const i=rules.indexOf(sel+' {');assert.ok(i>=0,sel);return rules.slice(i,rules.indexOf('}',i));};
const vars=b=>Object.fromEntries([...b.matchAll(/(--[\w-]+):([^;]+);/g)].map(m=>[m[1],m[2].trim()]));
const lum=h=>{const c=[1,3,5].map(i=>parseInt(h.slice(i,i+2),16)/255).map(v=>v<=.03928?v/12.92:((v+.055)/1.055)**2.4);return .2126*c[0]+.7152*c[1]+.0722*c[2];};
const ratio=(a,b)=>{const [x,y]=[lum(a),lum(b)].sort((p,q)=>q-p);return (x+.05)/(y+.05);};
test('loaded once, after every other stylesheet',()=>{
  const links=[...html.matchAll(/<link rel="stylesheet" href="([^"]+)"/g)].map(m=>m[1]);
  assert.equal(links.filter(h=>h==='/static/all-stocks.css').length,1);
  assert.equal(links.at(-1),'/static/all-stocks.css');
});
test('every selector is scoped to the All Stocks panel',()=>{
  const sels=[...rules.matchAll(/(^|})\s*([^{}@]+?)\s*\{/g)].map(m=>m[2]).filter(s=>!/^(from|to|\d+%)$/.test(s));
  assert.ok(sels.length>40);
  const top=s=>{const out=[];let d=0,cur='';for(const ch of s){if(ch==='(')d++;if(ch===')')d--;if(ch===','&&!d){out.push(cur);cur='';}else cur+=ch;}return [...out,cur];};
  for(const s of sels)for(const part of top(s))assert.match(part,/#all-stocks/,part);
});
test('presentation only: no change to row height, column widths, type sizes or content',()=>{
  for(const banned of [/--mp-row-height/,/--mp-stock-value-size/,/--mp-stock-symbol-size/,/grid-template-columns/,/content:attr/,/display:none/,/(^|[;{\s])order:/])
    assert.doesNotMatch(rules,banned);
  assert.doesNotMatch(rules,/\.st-row[^{]*\{[^}]*(^|[;{\s])(height|font-size|width):/);
});
test('palettes use 6-digit hex and keep the pinned OI-reduction colours',()=>{
  const light=vars(block('.mp-light #all-stocks.mp-terminal')),dark=vars(block('.mp-dark #all-stocks.mp-terminal'));
  for(const p of [light,dark])for(const k of ['--mp-row','--mp-row-alt','--mp-label','--mp-positive','--mp-negative','--mp-active'])assert.match(p[k],/^#[0-9a-f]{6}$/,k);
  assert.equal(light['--mp-oi-negative'],'#972c42');
  assert.equal(dark['--mp-oi-negative'],'#d07889');
  assert.equal(light['--mp-row'],'#ffffff');
  assert.equal(light['--mp-row-alt'],'#ffffff');
});
test('labels and market colours keep at least 4.5:1 contrast on both row tones',()=>{
  for(const sel of ['.mp-light #all-stocks.mp-terminal','.mp-dark #all-stocks.mp-terminal']){
    const p=vars(block(sel));
    for(const fg of ['--mp-ink','--mp-label','--mp-positive','--mp-negative','--mp-active','--mp-neutral'])
      for(const bg of ['--mp-row','--mp-row-alt','--mp-hover'])assert.ok(ratio(p[fg],p[bg])>=4.5,`${sel} ${fg} on ${bg}: ${ratio(p[fg],p[bg]).toFixed(2)}`);
  }
});
test('light rows stay white with an inset rule; O→C cells stay transparent',()=>{
  const b=block('.mp-light #all-stocks.mp-terminal .st-row');
  assert.match(b,/background:#ffffff/);
  assert.match(b,/box-shadow:inset/);
  assert.doesNotMatch(rules,/\.oc[^{]*\{[^}]*background/);
});
