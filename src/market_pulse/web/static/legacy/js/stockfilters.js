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
  'Steady OI': {steady:{values:['1']}},
};
export function rangeChips({h,f,cols,render}) {
  const chips = Object.entries(f.ranges || {}).map(([key,r]) => {
    const label = cols.find(c=>c.key===key)?.label || key;
    const text = r.values ? r.values.join(', ') : r.text != null ? r.text : r.min==null ? '≤ '+r.max : r.max==null ? '≥ '+r.min : r.min+' to '+r.max;
    return h('button',{type:'button',class:'fchip',onclick:()=>{delete f.ranges[key];render();},'aria-label':'Remove '+label+' filter'},label+' '+text+' ×');
  });
  return chips.length ? h('div',{class:'fchips'},...chips) : null;
}
export function rangeControls({h,f,cols,store,render}) {
  const saved=store.get('stockScreens',{}) || {}, options=cols.filter(c=>c.key!=='loc');
  const select=h('select',{class:'select','aria-label':'Filter metric'},...options.map(c=>h('option',{value:c.key,text:c.label})));
  const lo=h('input',{type:'number',step:'any',placeholder:'Min','aria-label':'Minimum'});
  const hi=h('input',{type:'number',step:'any',placeholder:'Max','aria-label':'Maximum'});
  const txt=h('input',{type:'text',placeholder:'Symbol contains','aria-label':'Filter text'});
  const error=h('span',{class:'muted',role:'status'});
  const locations=['Above PDH','Above PDV','Below PDV','Below PDL'];
  const loc=h('select',{class:'select',multiple:true,'aria-label':'Price locations'},...locations.map(k=>h('option',{value:k,text:k})));
  const categorical=h('select',{class:'select','aria-label':'Score or steady category'});
  const groups=[[-2,'Strong down'],[-1,'Down'],[0,'Mixed'],[1,'Up'],[2,'Strong up']];
  const field=h('span',{class:'mp-range-fields'},lo,hi);
  const update=()=>{
    const key=select.value, r=f.ranges?.[key];
    lo.value=r?.min??'';hi.value=r?.max??'';txt.value=r?.text??'';
    if(key==='location'){for(const o of loc.options)o.selected=!!r?.values?.includes(o.value);field.replaceChildren(loc);}
    else if(key==='ss' || key==='ssc' || key==='isc' || key==='steady'){
      const choices=key==='steady'?[[0,'Not steady'],[1,'Steady']]:groups;
      categorical.replaceChildren(...choices.map(([v,t])=>h('option',{value:String(v),text:t})));
      categorical.multiple=true;for(const o of categorical.options)o.selected=!!r?.values?.includes(o.value);field.replaceChildren(categorical);
    } else field.replaceChildren(...(key==='sym'?[txt]:[lo,hi]));
    error.textContent='';
  };
  select.addEventListener('change',()=>{f.filterMetric=select.value;update();});select.value=options.some(c=>c.key===f.filterMetric)?f.filterMetric:(options.some(c=>c.key==='mom')?'mom':options[0]?.key);update();
  const apply=()=>{const key=select.value;const chosen=key==='location'?loc:key==='ssc'||key==='isc'||key==='steady'?categorical:null;const values=chosen?Array.from(chosen.selectedOptions,o=>o.value):null;const rule=chosen?(values.length?{values}:null):key==='sym'?(txt.value.trim()?{text:txt.value.trim()}:null):parseRange(lo.value,hi.value);if(!rule){error.textContent='Enter a valid range or text.';return;}f.ranges={...f.ranges,[key]:rule};f.filterOpen=false;panel.open=false;render();};
  const screen=h('select',{class:'select','aria-label':'Saved screen'},h('option',{value:'',text:'Quick screens'}),...Object.keys(PRESETS).map(k=>h('option',{value:'p:'+k,text:k})),...Object.keys(saved).map(k=>h('option',{value:'s:'+k,text:k})));
  screen.addEventListener('change',()=>{const k=screen.value.slice(2);if(!k)return;const r=screen.value.startsWith('p:')?PRESETS[k]:saved[k];if(r){f.ranges=JSON.parse(JSON.stringify(r));render();}});
  const name=h('input',{type:'text',placeholder:'Screen name','aria-label':'Screen name',maxLength:60});
  const save=()=>{const k=name.value.trim();if(!k){error.textContent='Enter a screen name.';return;}saved[k]=JSON.parse(JSON.stringify(f.ranges||{}));store.set('stockScreens',saved);if(!Array.from(screen.options).some(o=>o.value==='s:'+k))screen.append(h('option',{value:'s:'+k,text:k}));screen.value='s:'+k;error.textContent='Screen saved.';name.value='';};
  const panel=h('details',{class:'mp-filter-panel',open:!!f.filterOpen},
    h('summary',{class:'mp-tool-btn'},'+ Add filter'),
    h('div',{class:'mp-filter-pop'},h('label',{class:'mp-field-label'},'Metric',select),field,
      h('button',{type:'button',class:'btn primary sm',onclick:apply},'Apply'),
      h('button',{type:'button',class:'btn ghost sm',onclick:()=>{delete f.ranges[select.value];f.filterOpen=false;render();}},'Remove condition'),
      h('div',{class:'mp-save-line'},name,h('button',{type:'button',class:'btn ghost sm',onclick:save},'Save screen')),
      h('button',{type:'button',class:'btn ghost sm',onclick:()=>{f.ranges={};f.filterOpen=false;render();}},'Clear ranges'),error));
  panel.addEventListener('toggle',()=>{if(panel.isConnected)f.filterOpen=panel.open;});
  return h('div',{class:'mp-filter-builder'},screen,panel);

}


// A fixed historical candle may not use its own session's completed close.
// Calendar-day subtraction is sufficient: the API resolves to a stored session on/before the cutoff.
export function rotationQuery({date,complete,liveLatest,atClose=true,demo}) {
  if (!date || demo || !/^\d{4}-\d{2}-\d{2}$/.test(date)) return null;
  const previous = new Date(date+'T00:00:00Z');
  previous.setUTCDate(previous.getUTCDate()-1);
  const cutoff = complete || liveLatest ? date : previous.toISOString().slice(0,10);
  return {date,cutoff,atClose,clock:liveLatest&&!complete?'auto':'daily',
    url:'/api/rotation/workspace?clock='+(liveLatest&&!complete?'auto':'daily')+'&date='+encodeURIComponent(cutoff)};
}
export function readRotation(payload, request) {
  const session=payload?.workspace?.row?.session, stocks=payload?.workspace?.stocks;
  if (typeof session!=='string'||!/^\d{4}-\d{2}-\d{2}$/.test(session)||session>request.cutoff) throw Error('Rotation snapshot is missing a valid point-in-time session.');
  if (!stocks || typeof stocks!=='object'||Array.isArray(stocks)) throw Error('Rotation stock map unavailable.');
  if (request.clock==='daily' && payload.workspace.row.provisional) throw Error('Provisional snapshot returned for a completed-session request.');
  if(request.clock==='auto'&&request.atClose===false&&session===request.date&&!payload.workspace.row.provisional)throw Error('Completed-session reading is later than the selected intraday time.');
  // Keep stock and group readings from the same published point-in-time generation.
  const groups=payload?.workspace?.groups||{};
  const map=Object.create(null);
  for(const [symbol,reading] of Object.entries(stocks)){
    if(reading && typeof reading==='object') map[symbol.trim().toUpperCase()]=reading;
  }
  if(!Object.keys(map).length)throw Error('Rotation snapshot contains no stock readings.');
  return {map,groups:{sector:Array.isArray(groups.sector)?groups.sector:[],industry:Array.isArray(groups.industry)?groups.industry:[]},session,provisional:!!payload.workspace.row.provisional,clock:payload.clock?.served||null,reason:payload.clock?.reason||null};
}
export function virtualRange(count,scrollTop,viewport,rowHeight=40,overscan=6){
  const first=Math.min(count,Math.max(0,Math.floor(scrollTop/rowHeight)-overscan));
  const end=Math.min(count,Math.max(first,Math.ceil((scrollTop+viewport)/rowHeight)+overscan));
  return {first,end};
}


// Display encoding only: preserve the indicator's strict qualifying threshold and missing-data semantics.
// Direction is OI change, not price direction. Do not infer an event from an unread candle.
export function oiPulseState(add,red,threshold,observed=true){
  if(!observed)return 'future';
  const valid=x=>typeof x==='number'&&Number.isFinite(x)&&x>=0;
  const a=valid(add)?add:null,b=valid(red)?red:null;
  if(a>0&&a>threshold)return 'add';
  if(b>0&&b>threshold)return 'red';
  if(a>0)return 'add-soft';
  if(b>0)return 'red-soft';
  return a===0&&b===0?'flat':'missing';
}
export function oiPulsePaths(states){
  const paths=Object.create(null);
  for(let i=0;i<states.length;i++){
    const key=states[i],x=i*10+1;
    // 8 by 8 units, two-unit gutters, equal geometry for every state.
    paths[key]=(paths[key]||'')+'M'+x+' 1h8v8h-8Z';
  }
  return paths;
}
