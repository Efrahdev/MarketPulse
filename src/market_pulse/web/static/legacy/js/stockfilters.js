// Pure, testable filter predicates plus compact ledger controls.
export function matchesRanges(row, ranges = {}, getters = {}) {
  return Object.entries(ranges || {}).every(([key, rule]) => {
    const get = getters[key];
    if (!get) return false;
    const x = get(row);
    if (rule.values) return x != null && rule.values.includes(String(x));
    if (rule.text != null) return String(x ?? '').toLowerCase().includes(rule.text.toLowerCase());
    return typeof x === 'number' && Number.isFinite(x) &&
      (rule.min == null || x >= rule.min) && (rule.max == null || x <= rule.max);
  });
}
export function parseRange(lo, hi) {
  const min = lo.trim() === '' ? null : Number(lo), max = hi.trim() === '' ? null : Number(hi);
  if ((min == null && max == null) || (min != null && !Number.isFinite(min)) || (max != null && !Number.isFinite(max)) || (min != null && max != null && min > max)) return null;
  return {min,max};
}
const PRESETS = {
  'Established leaders': {mom:{min:70,max:null},rs5:{min:0,max:null},rs20:{min:0,max:null}},
  'Early improvement': {rs5:{min:1,max:null},rs20:{min:null,max:0}},
  'Short build-up': {price:{min:null,max:0},oi:{min:2,max:null}},
};
export function rangeChips({h,f,cols,render}) {
  const chips = Object.entries(f.ranges || {}).map(([key,r]) => {
    const label = cols.find(c=>c.key===key)?.label || key;
    const text = r.values ? r.values.join(', ') : r.text != null ? r.text : r.min==null ? '≤ '+r.max : r.max==null ? '≥ '+r.min : r.min+' to '+r.max;
    return h('button',{type:'button',class:'fchip',onclick:()=>{delete f.ranges[key];render();},'aria-label':'Remove '+label+' filter'},label+' '+text+' ×');
  });
  return chips.length ? h('div',{class:'fchips'},...chips) : null;
}
export function rangeControls({h,f,cols,store,render,rotationAvailable}) {
  const saved=store.get('stockScreens',{}) || {}, options=cols.filter(c=>c.key!=='tier');
  const select=h('select',{class:'select','aria-label':'Filter metric'},...options.map(c=>h('option',{value:c.key,text:c.label})));
  const lo=h('input',{type:'number',step:'any',placeholder:'Min','aria-label':'Minimum'});
  const hi=h('input',{type:'number',step:'any',placeholder:'Max','aria-label':'Maximum'});
  const txt=h('input',{type:'text',placeholder:'Symbol contains','aria-label':'Filter text'});
  const error=h('span',{class:'muted',role:'status'});
  const field=h('span',{class:'mp-range-fields'},lo,hi);
  const update=()=>{field.replaceChildren(...(select.value==='sym'?[txt]:[lo,hi]));error.textContent='';};
  select.addEventListener('change',update);select.value=options.some(c=>c.key==='mom')?'mom':options[0]?.key;update();
  const apply=()=>{const key=select.value;const rule=key==='sym'?(txt.value.trim()?{text:txt.value.trim()}:null):parseRange(lo.value,hi.value);if(!rule){error.textContent='Enter a valid range or text.';return;}f.ranges={...f.ranges,[key]:rule};render();};
  const screen=h('select',{class:'select','aria-label':'Saved screen'},h('option',{value:'',text:'Quick screens'}),...Object.keys(PRESETS).map(k=>h('option',{value:'p:'+k,text:k})),...Object.keys(saved).map(k=>h('option',{value:'s:'+k,text:k})));
  screen.addEventListener('change',()=>{const k=screen.value.slice(2);if(!k)return;const r=screen.value.startsWith('p:')?PRESETS[k]:saved[k];if(r){f.ranges=JSON.parse(JSON.stringify(r));render();}});
  const name=h('input',{type:'text',placeholder:'Screen name','aria-label':'Screen name',maxLength:60});
  const save=()=>{const k=name.value.trim();if(!k){error.textContent='Enter a screen name.';return;}store.set('stockScreens',{...saved,[k]:f.ranges||{}});render();};
  return h('div',{class:'mp-filter-builder'},screen,select,field,h('button',{type:'button',class:'btn ghost sm',onclick:apply},'Apply'),name,h('button',{type:'button',class:'btn ghost sm',onclick:save},'Save screen'),h('button',{type:'button',class:'btn ghost sm',onclick:()=>{f.ranges={};render();}},'Clear ranges'),error,
    !rotationAvailable?h('small',{class:'muted',text:'Rotation readings unavailable or loading; active filters exclude missing values.'}):null);
}
