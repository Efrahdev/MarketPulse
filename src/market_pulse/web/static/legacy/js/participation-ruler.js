// Participation Ruler: prototype visual, native MarketPulse data. No demo rows or new requests.
import { state, store, hooks, D, RD, RA, cfg, code, inScope, present, evCount, evRead, windowLabel, val, isNum, openStock, buildupScores } from './core.js';
import { sessionLiveRun } from './strategy.js';
import { rulerCSS } from './participation-ruler-style.js';

const UI={mode:'unusual',order:'behavior',filter:{unusual:'all',steady:'all'},search:'',expanded:{unusual:new Set(),steady:new Set()},theme:'light',day:null};
const number=(x,d=0)=>isNum(x)?x.toFixed(d):'—';
const signed=(x,d=0)=>isNum(x)?(x>0?'+':'')+x.toFixed(d):'—';
const keyOf=s=>s.sym+'|'+s.dir;
const metric=(s,mode)=>mode==='unusual'?s.k:s.score;
const HI_RED=88; // Display threshold from prototype; applied to the EXISTING unwind percentile score, not a new severity model.
const filters={unusual:[['all','All'],['5','≥5'],['10','≥10'],['15','≥15'],['clash','Clashes']],steady:[['all','All'],['85','85+'],['90','90+'],['95','95+'],['highred','High Red']]};
function h(tag,attrs={},...children){
  const n=document.createElement(tag);
  for(const [k,v] of Object.entries(attrs)){if(v==null)continue;if(k==='class')n.className=v;else if(k==='text')n.textContent=v;else if(k==='style')Object.assign(n.style,v);else if(k.startsWith('on'))n.addEventListener(k.slice(2),v);else if(k==='value')n.value=v;else n.setAttribute(k,String(v));}
  n.append(...children.flat(Infinity).filter(x=>x!=null&&x!==false));return n;
}
const span=(cls,text)=>h('span',{class:cls,text});
const btn=(cls,text,fn,extra={})=>h('button',{type:'button',class:cls,text,onclick:fn,...extra});
function regime(sec,mode){
  if(!sec.activeN||!sec.denom)return 'breadth';
  if(mode==='steady')return sec.redN?'clash':sec.addN/sec.denom>=.28?'sweep':'breadth';
  const maxRed=Math.max(0,...sec.reduced.map(s=>s.k??0));
  // No prototype-only Financial Services exception: same behavioural rule for all sectors.
  if(sec.redN&&(maxRed>=8||sec.redN>=2))return 'clash';
  return (sec.addN/sec.denom>=.45&&sec.redN<=1)||(!sec.redN&&sec.addN/sec.denom>=.30)?'sweep':'breadth';
}
function sectorize(day,mode,signals,observed){
  const groups=new Map(),bySector=new Map();
  for(const m of day.stocks||[])if(inScope(m)){
    if(!bySector.has(m.sector))bySector.set(m.sector,new Set());
    bySector.get(m.sector).add(m.sym);
  }
  const map=day.layout.sectors.filter(s=>state.scope!=='fo'||s.sector!=='Unmapped');
  const entries=new Map(map.map(s=>[s.sector,s]));
  for(const sig of signals){
    const key=sig.sector||'Unmapped';
    if(!entries.has(key))entries.set(key,{sector:key,map_n:null});
    if(!groups.has(key))groups.set(key,new Map());
    const g=groups.get(key);g.set(keyOf(sig),sig);
  }
  return [...entries.values()].map((meta,mapIdx)=>{
    const name=meta.sector,all=[...(groups.get(name)?.values()||[])];
    const sort=(a,b)=>(metric(b,mode)??-Infinity)-(metric(a,mode)??-Infinity)||(b.x??-Infinity)-(a.x??-Infinity)||a.sym.localeCompare(b.sym);
    const added=all.filter(s=>s.dir==='added').sort(sort),reduced=all.filter(s=>s.dir==='reduced').sort(sort);
    const active=new Set(all.map(s=>s.sym)),members=new Set([...(bySector.get(name)||[]),...active]);
    // The server's sector map count is the denominator, not the number of signals.
    // If the map is inconsistent, expose the discrepancy, use enumerated constituents and flag it.
    const declared=isNum(meta.map_n)&&meta.map_n>=0?meta.map_n:null;
    const mismatch=declared!=null&&declared<members.size;
    const denom=declared==null||mismatch?members.size:declared;
    const silentN=[...members].filter(sym=>!active.has(sym)&&observed.has(sym)).length;
    const unknownN=Math.max(0,denom-active.size-silentN);
    const sec={key:name,code:code(name),name,mapIdx,added,reduced,all:[...added,...reduced],activeN:active.size,addN:added.length,redN:reduced.length,denom,silentN,unknownN,pct:denom&&unknownN<denom?Math.round(100*active.size/denom):null,mismatch};
    return {...sec,regime:regime(sec,mode)};
  });
}
function datasets(a,preview=null){
  const raw=RD(), rawIndex=preview??RA(), day=preview==null?D():raw, scan=raw.scans[rawIndex],seen=new Set(),signals=[];
  const at=preview??a, members=preview==null?present(a):raw.stocks.filter(m=>inScope(m)&&m.pres[at]);
  for(const m of members){
    const add=preview==null?evCount(m,'add',a):m.d.add_new?.[at],red=preview==null?evCount(m,'red',a):m.d.red_new?.[at];
    if(isNum(add)&&isNum(red))seen.add(m.sym);
    for(const [kind,count,dir] of [['add',add,'added'],['red',red,'reduced']]){
      if(!(count>0))continue;
      const k=raw.stockBy[m.sym]?.d?.[kind+'_k']?.[rawIndex]??null;
      const x=preview==null?evRead(m,kind,a):val(m,kind==='add'?'oi_added_pct':'oi_reduced_pct',at);
      signals.push({sym:m.sym,sector:m.sector,dir,k,x,px:val(m,'price_pct',at),isCrown:isNum(k)&&k>=15});
    }
  }
  const R=sessionLiveRun(),min=cfg().pulse_steady_min_score??80,steady=[],steadySeen=new Set();
  const dayDate=String(state.dayKey||'').split('|')[1]||raw.date;
  // Cumulative from the open through the exact closed capture; never use a later run.
  const capture=scan?.time;
  const live=[...(R.history||[]),R.live].find(r=>r&&r.as_of===dayDate&&r.scan_time===capture)||null;
  const sameDay=!!live&&live.as_of===dayDate;
  const ready=R.ready&&sameDay&&!live.roll_window;
  // The strategy publishes capture time, not the candle-start label.
  const rt=ready?raw.scans.findLastIndex((s,i)=>i<=rawIndex&&!s.eod&&!s.forming&&s.time===capture):-1;
  // No future strategy run may appear in an earlier candle.
  const available=ready&&rt>=0&&rt<=rawIndex;
  if(available)for(const q of live.steady||[]){
    const m=raw.stockBy[q.tv_symbol]||raw.stockBy[q.symbol];
    if(!m||!inScope(m))continue;
    if(q.usable_candles>0&&!q.provisional)steadySeen.add(m.sym);
    if(q.strong&&isNum(q.score)&&q.score>=min)
      steady.push({sym:m.sym,sector:m.sector,dir:'added',c:q.added_candles,n:q.usable_candles,score:q.score,ov:q.ov_vs_usual,net:q.net_units,side:q.side,priceOk:q.price_ok,isCrown:q.score>=95});
  }
  // High Red is a labelled mapping to the existing OI Unwinding ranker. It is not a symmetric steady score.
  // Only real net reductions, with observed unusual reductions and a score >=88, qualify for this visual filter.
  const highReady=available&&rt>=0;
  const redSeen=new Set();
  if(highReady){
    const ranks=buildupScores(rt,'unwind',raw);
    for(const m of raw.stocks||[]){
      if(!inScope(m)||!m.pres[rt])continue;
      const score=ranks.get(m.sym)?.score,net=val(m,'oi_pct',rt),k=m.d.red_k[rt],n=(m.d.ev_den||m.d.ev_obs)?.[rt];
      if(isNum(score)&&isNum(net)&&isNum(k)&&isNum(n)&&n>0)redSeen.add(m.sym);
      if(!isNum(score)||score<HI_RED||!isNum(net)||net>=0||!isNum(k)||k<=0)continue;
      steady.push({sym:m.sym,sector:m.sector,dir:'reduced',c:k,n,score,netPct:net,sev:isNum(m.d.red_pk?.[rt])?m.d.red_pk[rt]/100:null,isCrown:score>=90});
    }
  }
  // When High Red is unavailable a non-qualifying stock cannot be certified silent for both sides.
  for(const sym of steadySeen)if(!redSeen.has(sym))steadySeen.delete(sym);
  return {unusual:sectorize(day,'unusual',signals,seen),steady:sectorize(raw,'steady',steady,steadySeen),
    unusualScope:preview==null?windowLabel()+(scan?.eod||windowLabel().includes('picked')?'':' candle'):(scan?.range||scan?.label||scan?.time||'—')+' · preview',
    steadyScope:available?'Through '+capture+' · Score '+min+'+':'Through '+(capture||'—')+' · unavailable',
    min,available,highReady,steadyMessage:!R.ready?(R.error?'Strategy run unavailable: '+R.error:'Loading steady OI…'):!live?'No closed-candle steady calculation for '+dayDate+' at '+(capture||'this time')+'.':live.roll_window?'Rollover session: steady OI is not trusted.':!available?'Steady OI requires a closed intraday candle.':null};
}
function pass(st,mode,f){return f==='all'||f==='clash'||(f==='highred'?st.dir==='reduced':isNum(metric(st,mode))&&metric(st,mode)>=Number(f))}
function sectorPass(sec,mode,f){return f==='all'||(f==='clash'?sec.regime==='clash':sec.all.some(s=>pass(s,mode,f)))}
// Display intensity only; filters, signal scores and qualification remain unchanged.
function tier(st,mode){const q=metric(st,mode);return !isNum(q)?0:q>=(mode==='unusual'?10:90)?2:1}
const side=s=>s.dir==='added'?'add':'red';
function chipTone(st,mode){return side(st)+'-'+(tier(st,mode)===2?'hi':'mid')}
function labelDir(st,mode){return mode==='unusual'?(st.dir==='added'?'Unusual Addition':'Unusual Reduction'):(st.dir==='added'?'Consistent Addition':'High Unwind Score')}
const matches=(st,q)=>st.sym.toUpperCase().includes(q);
// Wider leader column: retain the strongest original names, then add the next
// ranked names without changing signal eligibility or the underlying scores.
function leaderNames(sec,mode){
 const threshold=mode==='unusual'?5:85,high=mode==='unusual'?10:90;
 const clash=sec.redN&&(sec.regime==='clash'||mode==='steady');
 const take=(list,min,max)=>list.slice(0,Math.min(max,Math.max(min,list.filter(s=>isNum(metric(s,mode))&&metric(s,mode)>=threshold).length)));
 if(clash){
  const addMin=sec.added.length>1&&metric(sec.added[1],mode)>=high?2:1;
  const added=take(sec.added,addMin,3),reduced=take(sec.reduced,2,3);
  return {added,reduced};
 }
 const addMin=sec.added.length>=3&&metric(sec.added[2],mode)>=high?3:2;
 const reduced=sec.redN&&(!sec.addN||sec.reduced[0].k>=7)?take(sec.reduced,1,2):[];
 return {added:take(sec.added,addMin,Math.max(2,5-reduced.length)),reduced};
}
function totals(list){return list.reduce((t,s)=>({a:t.a+s.addN,r:t.r+s.redN}),{a:0,r:0})}
function stockRows(st,sec,mode){
 if(mode==='unusual')return [[st.dir==='added'?'OI added %':'OI reduced %',isNum(st.x)?number(st.x)+'% · '+number(st.x/100,1)+'× avg':'—'],['Unusual '+(st.dir==='added'?'adds':'cuts')+' today (k)',number(st.k)],['Day Price %',signed(st.px,1)+(isNum(st.px)?'%':'')],['Sector',sec.name]];
 if(st.dir==='added')return [['Above-avg OI candles',number(st.c)+' of '+number(st.n)],['Steady score',number(st.score,1)+' / 100'],['OV vs usual',isNum(st.ov)?number(st.ov,2)+'×':'—'],['Net OI units',signed(st.net,1)+' avg candles'],['Price direction',st.side||'—'],['Price condition',st.priceOk==null?'—':st.priceOk?'yes':'no']];
 return [['Unusual reduction candles',number(st.c)+' of '+number(st.n)],['Existing unwind percentile score',number(st.score)+' / 100'],['Peak reduction / own average',isNum(st.sev)?number(st.sev,1)+'×':'—'],['Session net OI %',signed(st.netPct,1)+'%'],['Sector',sec.name]];
}
export function participationRuler(a,{preview=null,compact=false}={}){
 const previous=document.activeElement?.shadowRoot?.activeElement;
 const restoreSearch=previous?.classList.contains('search-input')?{start:previous.selectionStart,end:previous.selectionEnd}:null;
 const model=datasets(a,preview),host=h('section',{class:'participation-ruler','aria-label':'OI by sector Participation Ruler'});
 if(UI.day!==state.dayKey){UI.day=state.dayKey;UI.expanded.unusual.clear();UI.expanded.steady.clear();state.oi.pulseSector=null;}
 const shadow=host.attachShadow({mode:'open'});
 const style=h('style',{text:rulerCSS}),shell=h('div',{class:'shell'+(compact?' compact':''),'data-theme':compact?(store.get('theme',(cfg().theme||'dark').toLowerCase().startsWith('light')?'light':'dark')==='dark'?'dark':'light'):UI.theme}),instrument=h('section',{class:'instrument',tabindex:'0','aria-label':'Participation Ruler'});
 shell.append(instrument);shadow.append(style,shell);
 const tooltip=h('div',{class:'tooltip',role:'tooltip'});shell.append(tooltip);
 const hide=()=>tooltip.classList.remove('visible');
 const position=e=>{const w=tooltip.offsetWidth||250;const x=Math.max(w/2+6,Math.min(window.innerWidth-w/2-6,e.clientX));const above=e.clientY>tooltip.offsetHeight+22;tooltip.style.left=x+'px';tooltip.style.top=(above?e.clientY-12:e.clientY+18)+'px';tooltip.style.transform=above?'translate(-50%,-100%)':'translateX(-50%)'};
 function show(title,dir,rows,e,note,color){tooltip.replaceChildren(h('div',{class:'tip-head'},span('tip-sym',title),h('span',{class:'tip-dir',text:dir,style:{color:color||'var(--tip-muted)'}})),h('div',{class:'tip-rows'},...rows.map(([l,v])=>h('div',{class:'tip-r'},span('',l),h('b',{text:v})))),note?h('div',{class:'tip-foot',text:note}):null);tooltip.classList.add('visible');position(e);}
 let ledger,expand,searchInput,matchPill,modeButtons,orderButtons,filterGroup,title,scope,counter,axisLeft,axisRight,crown,legAdd,legRed,legCrown,notice;
 const button=(cls,txt,fn,extra)=>btn(cls,txt,fn,extra);
 const setMode=m=>{if(UI.mode!==m){UI.mode=m;hide();render();}};
 const modeToggle=h('div',{class:'mode-toggle',role:'tablist','aria-label':'OI mode'});
 modeButtons={};
 for(const mode of ['unusual','steady']){
  const t=totals(model[mode]),b=button('mode-btn','',()=>setMode(mode),{role:'tab','data-mode':mode,'aria-selected':mode===UI.mode});
  b.append(span('mode-label',mode==='unusual'?'Unusual OI':'Steady OI'),h('span',{class:'mode-counts'},span('mc-add',mode==='steady'&&!model.available?'—':'+'+t.a),span('mc-red',mode==='steady'&&!model.highReady?'—':'−'+t.r)));
  if(mode==='steady')b.title='Steady additions through the selected closed candle and existing high unwind score';
  modeButtons[mode]=b;modeToggle.append(b);
 }
 const theme=button('theme-btn',UI.theme==='light'?'☾':'☀',()=>{UI.theme=UI.theme==='light'?'dark':'light';shell.dataset.theme=UI.theme;theme.textContent=UI.theme==='light'?'☾':'☀';},{'aria-label':'Switch light or dark theme'});
 title=h('h2',{class:'inst-title'});scope=span('scope-pill','');counter=span('sec-counter','');
 const header=h('header',{class:'inst-head'},h('div',{class:'head-left'},h('div',{class:'kicker',text:'02 / OI BY SECTOR'}),h('div',{class:'title-line'},span('title-accent',''),title,scope)),h('div',{class:'head-right'},modeToggle,counter,compact?null:theme));
 orderButtons={};const order=h('div',{class:'seg',role:'group','aria-label':'Sector ordering'});
 for(const [k,t] of [['behavior','Behavioral'],['map','Fixed Map Order']]){const b=button('seg-btn',t,()=>{UI.order=k;render()});orderButtons[k]=b;order.append(b);}
 filterGroup=h('div',{class:'filter-group',role:'group','aria-label':'Conviction filter'});
 searchInput=h('input',{class:'search-input',type:'text',placeholder:'Search ticker or sector...',autocomplete:'off','aria-label':'Search ticker or sector',value:UI.search,oninput:e=>{UI.search=e.target.value;renderLedger();}});
 matchPill=span('match-pill','');expand=button('expand-btn','Expand all',()=>{const list=filtered();const set=UI.expanded[UI.mode];const allOpen=list.length&&list.every(s=>set.has(s.key));list.forEach(s=>allOpen?set.delete(s.key):set.add(s.key));renderLedger();});
 const toolbar=h('div',{class:'cmd-bar'},h('div',{class:'cmd-left'},order,filterGroup),h('div',{class:'cmd-right'},h('div',{class:'search-wrap'},searchInput,span('search-kbd','/')),matchPill,expand));
 axisLeft=span('sh-add','');axisRight=span('sh-red','');crown=span('crown-key','');
 const scale=h('div',{class:'scale-header','aria-hidden':'true'},h('div',{class:'sh-sec'},span('','SECTOR · CONSTITUENTS'),span('','ACTIVE %')),h('div',{class:'sh-axis'},axisLeft,span('','25%'),span('','50%'),span('','75%'),axisRight),h('div',{class:'sh-leaders'},span('','HIGH-CONVICTION NAMES (CLICK ROW)'),crown));
 notice=h('div',{class:'notice',role:'status'});ledger=h('div',{class:'ledger'});
 legAdd=span('','');legRed=span('','');legCrown=span('','');
 const swatches=k=>h('span',{class:'sw-strip'},...[1,2].map(i=>h('span',{class:'sw',style:{background:'var(--'+k+'-'+i+')'}})));
 const foot=h('footer',{class:'inst-foot'},h('div',{class:'leg-row'},h('span',{class:'leg-item'},legAdd,swatches('add')),h('span',{class:'leg-item'},legRed,swatches('red')),h('span',{class:'leg-item'},span('crown-swatch',''),legCrown),h('span',{class:'leg-item'},span('sw silent',''),'Silent constituent'),h('span',{class:'leg-item'},span('sw unknown',''),'Unavailable')),h('div',{class:'kbd-row'},...['U Unusual','S Steady','/ Search','Esc Reset'].map(s=>{const [key,word]=s.split(' ');return h('span',{},span('kbd',key),' '+word)})));
 instrument.append(header,toolbar,notice,scale,ledger,foot);
 function filtered(){return model[UI.mode].filter(s=>sectorPass(s,UI.mode,UI.filter[UI.mode]));}
 function syncExpand(){const list=filtered();expand.textContent=list.length&&list.every(s=>UI.expanded[UI.mode].has(s.key))?'Collapse all':'Expand all';expand.disabled=!list.length;}
 function buildRow(sec){
  const mode=UI.mode,f=UI.filter[mode],q=UI.search.trim().toUpperCase(),set=UI.expanded[mode],hit=!q||sec.all.some(s=>matches(s,q))||sec.code.includes(q)||sec.name.toUpperCase().includes(q);
  const auto=!!q&&sec.all.some(s=>matches(s,q));let opened=set.has(sec.key)||auto;
  const block=h('div',{class:'row-block'+(compact&&state.oi.pulseSector===sec.key?' is-filtered':'')+(opened?' is-open':'')+(!hit?' is-dimmed':'')+(!sec.activeN?' is-quiet':'')});
  const row=h('div',{class:'row-main',tabindex:'0',role:'button','aria-expanded':opened,'aria-label':sec.name+' '+sec.activeN+' active of '+sec.denom});
  const toggle=()=>{opened=!opened;if(opened)set.add(sec.key);else set.delete(sec.key);block.classList.toggle('is-open',opened);row.setAttribute('aria-expanded',String(opened));drawer.inert=!opened;syncExpand();
    if(compact&&preview==null){state.oi.pulseSector=opened?sec.key:(state.oi.pulseSector===sec.key?null:state.oi.pulseSector);hooks.render();}
  };
  row.addEventListener('click',toggle);row.addEventListener('keydown',e=>{if(e.target===row&&(e.key==='Enter'||e.key===' ')){e.preventDefault();toggle();}});
  const badge=sec.regime==='breadth'?null:span('sec-badge '+(sec.regime==='sweep'?'sweep':mode==='steady'?'highred':'clash'),sec.regime==='sweep'?'Sweep':mode==='steady'?'High Red':'Clash');
  const ratio=h('span',{class:'sec-ratio'},(sec.pct==null?'—':sec.activeN)+'/'+sec.denom,sec.activeN?' · ':null,sec.activeN?span('sr-add','+'+sec.addN):null,sec.redN?' ':null,sec.redN?span('sr-red','−'+sec.redN):null);
  const identity=h('div',{class:'col-sec'},h('div',{class:'sec-id'},h('div',{class:'sec-top'},span('sec-code',String(sec.code).toUpperCase().trim().replace(/\s+/g,'-')),badge),h('span',{class:'sec-name',title:sec.name,text:sec.name})),h('div',{class:'sec-stat'},span('sec-pct',sec.pct==null?'—':sec.pct+'%'),ratio));
  const ticks=new Map(),chips=new Map(),caps=new Map(),bar=h('div',{class:'ruler-bar','aria-label':'Each slot is one constituent; split slot means both directions'});
  const gridlines=h('div',{class:'ruler-gridlines','aria-hidden':'true'},...[25,50,75].map(n=>h('span',{class:'r-line',style:{left:n+'%'}})));
  const ruler=h('div',{class:'col-ruler'},gridlines,bar),leaders=h('div',{class:'col-leaders'});
  function link(st,el,map){const k=keyOf(st);map.set(k,el);const on=e=>{for(const m of [ticks,chips,caps])m.get(k)?.classList.add('is-linked');show(st.sym,labelDir(st,mode),stockRows(st,sec,mode),e,'Click to open the stock in a new tab','var(--'+side(st)+'-ink)');};const off=()=>{for(const m of [ticks,chips,caps])m.get(k)?.classList.remove('is-linked');hide();};el.addEventListener('pointerenter',on);el.addEventListener('pointermove',position);el.addEventListener('pointerleave',off);el.addEventListener('focus',()=>{const r=el.getBoundingClientRect();on({clientX:r.left+r.width/2,clientY:r.top});});el.addEventListener('blur',off);el.addEventListener('click',e=>{e.stopPropagation();hide();openStock(st.sym);});}
  function tick(st){const dim=(q&&!matches(st,q))||!pass(st,mode,f);const t=h('button',{type:'button',class:'tick active'+(st.isCrown?' has-crown':'')+(q&&matches(st,q)?' is-matched':'')+(dim?' is-dimmed':''),style:{background:tier(st,mode)?'var(--'+side(st)+'-'+tier(st,mode)+')':'var(--silent)'},'aria-label':st.sym+' '+labelDir(st,mode)+' '+number(metric(st,mode))});link(st,t,ticks);return t;}
  const reductions=new Map(sec.reduced.map(s=>[s.sym,s])),dual=new Set();
  for(const st of sec.added){const red=reductions.get(st.sym);if(red){dual.add(st.sym);bar.append(h('div',{class:'split-slot',title:'Both addition and reduction in the selected readings'},tick(st),tick(red)));}else bar.append(tick(st));}
  for(const [n,cls,label] of [[sec.silentN,'silent','Silent constituents'],[sec.unknownN,'unknown','Unavailable constituents']]){
   for(let i=0;i<n;i++){const t=h('span',{class:'tick '+cls+(q?' is-dimmed':'')});t.addEventListener('pointerenter',e=>show(n+' '+label.toLowerCase(),number(sec.denom?100*n/sec.denom:null)+'%',[['Sector',sec.name],['Active / Total',sec.activeN+' / '+sec.denom]],e));t.addEventListener('pointermove',position);t.addEventListener('pointerleave',hide);bar.append(t);}
  }
  [...sec.reduced].reverse().filter(st=>!dual.has(st.sym)).forEach(st=>bar.append(tick(st)));
  const shown=new Set();function addChip(st){shown.add(st.sym);const ch=h('button',{type:'button',class:'l-chip '+chipTone(st,mode)+(q&&matches(st,q)?' is-matched':''),'aria-label':st.sym+' '+labelDir(st,mode)+' '+number(metric(st,mode))+(st.isCrown?' · extreme outlier':'')},span('l-sym',st.sym),st.isCrown?h('span',{class:'outlier-dot',title:'Extreme outlier','aria-hidden':'true'}):null,span('l-score',number(metric(st,mode))));link(st,ch,chips);leaders.append(ch);}
  if(!sec.activeN)leaders.append(span('quiet-note',sec.unknownN===sec.denom&&sec.denom?'Readings unavailable':'Quiet in '+(mode==='unusual'?'this candle':'this reading')));
  else{
   const lead=leaderNames(sec,mode);
   lead.added.forEach(addChip);
   if(lead.added.length&&lead.reduced.length)leaders.append(span('clash-vs','⚔'));
   lead.reduced.forEach(addChip);
   const rem=sec.activeN-shown.size;if(rem>0)leaders.append(span('more-tag','+'+rem));
  }
  row.append(identity,ruler,leaders);
  function cap(st){const el=h('button',{type:'button',class:'cap-pill '+side(st)+(st.isCrown?' is-crown':'')+(q&&matches(st,q)?' is-matched':'')},span('cap-sym',st.sym),st.isCrown?h('span',{class:'outlier-dot',title:'Extreme outlier','aria-hidden':'true'}):null,mode==='steady'&&st.dir==='added'?span('cap-sec-val','sc '+number(st.score)):null,span('cap-k',number(mode==='unusual'?st.k:st.c)));link(st,el,caps);return el;}
  const column=(list,dir)=>h('div',{},h('div',{class:'d-col-head '+dir},span('',dir==='add'?(mode==='unusual'?'Unusual OI Additions':'Consistent OI Additions (Score '+model.min+'+)'):(mode==='unusual'?'Unusual OI Reductions':'High Red · existing unwind score ≥'+HI_RED)),span('',(dir==='add'?'+':'−')+list.length)),h('div',{class:'capsule-grid'},...list.map(cap),!list.length?h('div',{class:'d-empty',text:mode==='steady'&&dir==='red'&&!model.highReady?'Matching reduction reading unavailable.':'None in this window.'}):null));
  const drawer=h('div',{class:'drawer-wrap'},h('div',{class:'drawer-clip'},h('div',{class:'drawer-inner'},h('div',{class:'drawer-summary'},h('span',{},h('strong',{text:sec.name}),' · Active: ',h('strong',{text:sec.activeN+'/'+sec.denom+' ('+(sec.pct??'—')+'%)'}),' · Silent: ',h('strong',{text:sec.silentN}),' · Unavailable: ',h('strong',{text:sec.unknownN}),' · Net count: ',h('strong',{text:signed(sec.addN-sec.redN)})),span('','Click any capsule to open stock page')),h('div',{class:'drawer-cols'},column(sec.added,'add'),column(sec.reduced,'red')))));
  drawer.inert=!opened;if(sec.mismatch)identity.title='Sector map count inconsistent; denominator uses enumerated constituents.';
  block.append(row,drawer);return block;
 }
 function renderLedger(){
  hide();const mode=UI.mode,q=UI.search.trim().toUpperCase(),list=filtered();
  const hits=new Set(model[mode].flatMap(s=>s.all.filter(st=>q&&(matches(st,q)||s.code.includes(q)||s.name.toUpperCase().includes(q))).map(st=>st.sym)));
  matchPill.textContent=hits.size+' match'+(hits.size===1?'':'es');matchPill.classList.toggle('visible',!!q);
  if(!list.length){ledger.replaceChildren(h('div',{class:'empty-state',text:'No sectors match the active filter.'}));syncExpand();return;}
  if(UI.order==='map')ledger.replaceChildren(...list.map(buildRow));
  else if(compact)ledger.replaceChildren(...[...list].sort((a,b)=>(b.pct??-1)-(a.pct??-1)||b.activeN-a.activeN||a.mapIdx-b.mapIdx).map(buildRow));
  else{
   const groups=[['01 · INSTITUTIONAL SWEEPS',mode==='unusual'?'High sector participation · overwhelming OI addition':'Consistent whole-day OI addition across sector constituents','sweep',(a,b)=>(b.pct??0)-(a.pct??0)||b.addN-a.addN],['02 · '+(mode==='unusual'?'ACTIVE CLASHES':'ACTIVE CLASHES & HIGH REDUCTIONS'),mode==='unusual'?'Two-sided OI addition vs OI reduction inside the same sector':'Sectors flagged with high existing unwind score','clash',(a,b)=>b.redN-a.redN||(b.pct??0)-(a.pct??0)],['03 · BROAD BREADTH & POCKETS','Large-universe breadth, selective single-name activity, and quiet sectors','breadth',(a,b)=>b.activeN-a.activeN||(b.pct??0)-(a.pct??0)]];
   ledger.replaceChildren(...groups.flatMap(([title,desc,reg,sort])=>{const items=list.filter(s=>s.regime===reg).sort(sort);return items.length?[h('div',{class:'group-bar',title:reg==='sweep'?'Participation pattern only; OI does not identify institutional ownership.':null},h('div',{class:'group-title'},title,span('group-cnt','('+items.length+')')),span('group-desc',desc)),...items.map(buildRow)]:[];}));
  }syncExpand();
 }
 function render(){
  const m=UI.mode,un=m==='unusual',list=model[m];title.textContent=un?'Unusual OI by sector':'Steady OI by sector';scope.textContent=un?model.unusualScope:model.steadyScope;scope.className='scope-pill '+(un?'is-unusual':'is-steady');scope.title=scope.textContent+(un?'':' · Cumulative from open. High Red: existing unwind percentile ≥88 with net OI below zero and at least one unusual reduction.');
  counter.replaceChildren(h('strong',{text:!un&&!model.available?'—':list.filter(s=>s.activeN>0).length}),' of '+list.length+' sectors');
  axisLeft.textContent=un?'0% ADDED →':'0% CONSISTENT ADDITION →';axisRight.textContent=un?'← REDUCED 100%':'← HIGH UNWIND 100%';
  crown.replaceChildren(span('crown-swatch',''),un?' ≥15 OUTLIER':' 95+ / 90+ RED');
  legAdd.textContent=un?'OI ADDITION · ≥10 DEEP':'CONSISTENT ADDITION · 90+ DEEP';legRed.textContent=un?'OI REDUCTION · ≥10 DEEP':'HIGH UNWIND SCORE · 90+ DEEP';legCrown.textContent=un?'Extreme outlier (≥15 repeats)':'Extreme outlier (95+ addition / 90+ unwind)';
  notice.textContent=un?'':model.steadyMessage||'High Red: existing unwind percentile score ≥88, net session OI below zero and at least one unusual reduction. Not a steady-reduction severity score.';
  notice.hidden=un||!model.steadyMessage;for(const [k,b] of Object.entries(modeButtons)){b.classList.toggle('active',k===m);b.setAttribute('aria-selected',String(k===m));}
  for(const [k,b] of Object.entries(orderButtons))b.classList.toggle('active',k===UI.order);
  if(!model.highReady&&m==='steady'&&UI.filter[m]==='highred')UI.filter[m]='all';
  filterGroup.replaceChildren(...filters[m].map(([k,t])=>{const b=button('f-btn'+(k===UI.filter[m]?' active':'')+(k==='highred'?' is-red-filter':''),t,()=>{UI.filter[m]=k;render()});b.disabled=k==='highred'&&!model.highReady;b.setAttribute('aria-pressed',String(k===UI.filter[m]));return b;}));
  renderLedger();
 }
 // Local shortcuts: cannot steal the application's global search, timeline or modal controls.
 shadow.addEventListener('keydown',e=>{if(e.ctrlKey||e.altKey||e.metaKey)return;const typing=e.target===searchInput;if(e.key==='Escape'){e.stopPropagation();if(UI.search){UI.search='';searchInput.value='';searchInput.blur();}else {UI.expanded[UI.mode].clear();if(compact&&state.oi.pulseSector){state.oi.pulseSector=null;hooks.render();return;}}render();}else if(!typing&&['/','u','U','s','S'].includes(e.key)){e.preventDefault();e.stopPropagation();if(e.key==='/')searchInput.focus();else setMode(e.key.toLowerCase()==='u'?'unusual':'steady');}else if(typing)e.stopPropagation();});
 render();
 if(restoreSearch)queueMicrotask(()=>{if(host.isConnected){searchInput.focus({preventScroll:true});searchInput.setSelectionRange(restoreSearch.start,restoreSearch.end);}});
 return host;
}

// Shared native data contract for the approved Pulse presentation; no changes to eligibility or scores.
export { datasets as pulseSectorDatasets };
