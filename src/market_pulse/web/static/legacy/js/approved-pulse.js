// Native adapter for the approved 9 December design. All market observations
// come from the existing dashboard snapshot or the closed-candle strategy run.
import {state,store,RD,RA,winPicks,mkt,gNow,st,cfg,isNum,fmt,fmtSigned,hhmm,vitals,intervalStreak,hooks,val,inScope,openStock} from './core.js';
import {s,pulseInfo} from './util.js';
import {openVital,vfOk,vfCount,linkTo} from './links.js';
import {slotPixel,lineSegments} from './precision-pulse.js';
import {pulseSectorDatasets} from './participation-ruler.js';
import {sessionLiveRun} from './strategy.js';
import {approvedCSS,approvedMarkup,approvedMastCSS} from './approved-pulse-style.js';

const CUP='var(--cup, #089981)',CDN='var(--cdn, #F23645)';
/* Round axis step (1, 2 or 5 x 10^n), the same rule the stock-detail chart uses. */
const niceStep=r=>{const e=10**Math.floor(Math.log10(r)),f=r/e;return (f<=1?1:f<=2?2:f<=5?5:10)*e;};
const PL=49,PR=44,ink='var(--ink-primary)',muted='var(--ink-muted)',up='var(--pos-solid)',down='var(--neg-solid)',oi='var(--series-oi)',price='var(--series-price-neg)',rv='var(--series-rvol)';
const n=v=>isNum(v)?String(v):'—';
const percent=v=>isNum(v)?fmtSigned(v,2,'%'):'—';
const sign=v=>isNum(v)?fmtSigned(v,0):'—';
const UI={day:null,mode:'steady',filter:null,search:'',sort:{key:'share',dir:-1},expanded:{steady:new Set(),unusual:new Set()},priceOpen:false,priceScroll:0};
let activeObserver=null, activeHost=null, activePaletteCallback=null;
function node(tag,attrs={},...children){
  const el=document.createElement(tag);
  for(const [k,v] of Object.entries(attrs)){
    if(v==null)continue;
    if(k==='class')el.className=v;
    else if(k==='text')el.textContent=String(v);
    else if(k==='style')Object.assign(el.style,v);
    else if(k.startsWith('on'))el.addEventListener(k.slice(2),v);
    else if(k==='value')el.value=v;
    else el.setAttribute(k,String(v));
  }
  el.append(...children.flat(Infinity).filter(x=>x!=null&&x!==false));return el;
}
const span=(cls,text,title)=>node('span',{class:cls,text,title});
const btn=(cls,text,fn,attrs={})=>node('button',{type:'button',class:cls,text,onclick:fn,...attrs});
/* Size numeric runs independently, preserving all original text and controls.
   The approved constituent column and its header are deliberately excluded. */
export function applyPulseNumbers(root){
  const walker=document.createTreeWalker(root,NodeFilter.SHOW_TEXT), pending=[];
  while(walker.nextNode()){
    const t=walker.currentNode,p=t.parentElement;
    if(p&&!p.closest('.pulse-number,.constituents-cell,.sector-col-head > :nth-child(6),svg,style,script,textarea,option,kbd')&&/[0-9]/.test(t.data))pending.push(t);
  }
  for(const t of pending){
    const value=t.data,frag=document.createDocumentFragment();
    const re=/[+−-]?[0-9]+(?:[.,:/–-][0-9]+)*(?:%|×)?/g;
    let end=0;
    for(const m of value.matchAll(re)){
      if(m.index>end)frag.append(value.slice(end,m.index));
      frag.append(span('pulse-number',m[0]));end=m.index+m[0].length;
    }
    if(end<value.length)frag.append(value.slice(end));
    if(end)t.replaceWith(frag);
  }
}
/* Previous-day level rows for the PD strip. Same arithmetic as the former levels card, unchanged:
   share = qualifying / valid readings; the change is the qualifying-count difference against the previous reading,
   shown only when the valid base moved by at most 10% (otherwise n/c). Pure, so tests can pin it. */
/** NIFTY 50's own 15-minute candles from the Home payload (the benchmark record's candle_open/high/low and close,
 * as % of its previous close), so the Price card draws real OHLC; no candle is made up. A scan without all four
 * values, or without a previous close, has no candle. */
export function indexCandles(rec,ts){
  const out=new Map();if(!rec)return out;
  for(const t of ts){
    const pc=val(rec,'pd_close',t),o=val(rec,'candle_open',t),h=val(rec,'candle_high',t),l=val(rec,'candle_low',t),c=val(rec,'close',t);
    if(!(isNum(pc)&&pc>0&&isNum(o)&&isNum(h)&&isNum(l)&&isNum(c)))continue;
    const p=z=>100*(z/pc-1);out.set(t,{o:p(o),h:p(h),l:p(l),c:p(c),up:c>=o});
  }
  return out;
}
export function pdItems(rows){
  return rows.map(r=>{
    const share=isNum(r.k)&&r.n>0?100*r.k/r.n:null,was=isNum(r.pk)&&r.pn>0?100*r.pk/r.pn:null;
    const comparable=isNum(r.n)&&isNum(r.pn)&&r.pn>0&&Math.abs(r.n-r.pn)/r.pn<=.1;
    const delta=comparable&&isNum(r.k)&&isNum(r.pk)?r.k-r.pk:null;
    const tone=!isNum(delta)||!delta?'flat':r.good===0?'flat':delta*r.good>0?'pos':'neg';
    const pill=isNum(delta)?sign(delta):!comparable&&isNum(r.pk)&&isNum(r.k)?'n/c':'—';
    return {...r,share,was,comparable,delta,tone,pill,pct:share==null?'—':Math.round(share)+'%'};
  });
}
const hue=v=>!isNum(v)||v===0?'neutral':v>0?'pos':'neg';
/* Expanded NIFTY 50 chart, OI strip (owner, 15 Dec 2026). A candle is named by its start, drawn at its slot's centre. */
/** The start minute of the slot under a pointer `pos` px into a plot `w` px wide: slotPixel's inverse; null outside
 * the session. */
export function slotAt(pos,w,open,close,tf,left=PL,right=PR){
  const inner=w-left-right;if(!(inner>0)||!(tf>0))return null;
  const m=open+(pos-left)/inner*Math.max(tf,close-open);
  return m<open||m>=close?null:open+Math.floor((m-open)/tf)*tf;
}
/** A slot inside the drawn session (first to last candle) with no stored scan is a gap: it reads as nothing, never as
 * the neighbouring candle. Outside that span the pointer keeps the nearest candle, as on every other chart. */
export function gapAt(slot,ts,xs){
  if(slot==null||!ts.length||slot<xs[ts[0]]||slot>xs[ts.at(-1)])return null;
  return ts.some(t=>xs[t]===slot)?null:slot;
}
/** The strip's reading of stored scan t (q = that scan's own market-group record, st(group,t)), or of a gap slot.
 * Values are the server's fields as stored, the same ones the Participation and OI · RVOL cards read: nothing is
 * recalculated or combined across picked candles. null = no reading (shown as —); 0 is a reading. */
export function oiReadout(raw,t,q,gap,tf){
  const none={add:null,red:null,up:null,n:null,med:null,forming:false};
  if(gap!=null)return {...none,kind:'gap',time:hhmm(gap),range:hhmm(gap)+'–'+hhmm(Math.min(raw.close,gap+tf))};
  const sc=t==null?null:raw.scans[t];
  if(!sc)return {...none,kind:'none',time:'—',range:'—'};
  const counted=sc.candles>0,oiN=isNum(q.oi_n)&&q.oi_n>0;
  return {kind:'scan',time:hhmm(raw.xs[t]),range:sc.range||hhmm(raw.xs[t]),forming:!!sc.forming,
    add:counted&&isNum(q.add_new)?q.add_new:null,red:counted&&isNum(q.red_new)?q.red_new:null,
    up:oiN&&isNum(q.oi_up)?q.oi_up:null,n:oiN?q.oi_n:null,med:isNum(q.oi_med)?q.oi_med:null};
}
const metric=(c,mode)=>mode==='steady'?c.score:c.k;
const scoreText=(c,mode)=>isNum(metric(c,mode))?String(Math.round(metric(c,mode))):'—';
// Stable baseline rank follows the existing share-descending order, regardless
// of the display sort or search filter. Missing readings always sort last.
export function sortPulseSectors(sectors,key='share',dir=-1,mode='unusual'){
  const baseline=[...sectors].sort((a,b)=>(b.pct??-1)-(a.pct??-1)||b.activeN-a.activeN||a.mapIdx-b.mapIdx);
  const ranks=new Map(baseline.map((s,i)=>[s.key,i+1]));
  const value=s=>{
    switch(key){
      case 'rank':return ranks.get(s.key);
      case 'sector':return String(s.code).toUpperCase();
      case 'share':return s.pct;
      case 'breadth':return s.pct==null?null:s.activeN;
      case 'trend':return s.pct==null||!s.denom?null:(s.addN-s.redN)/s.denom;
      case 'constituents':{
        const scores=s.all.map(c=>metric(c,mode)).filter(isNum);
        return scores.length?Math.max(...scores):null;
      }
      default:return ranks.get(s.key);
    }
  };
  const ordered=[...baseline].sort((a,b)=>{
    const x=value(a),y=value(b);
    if(x==null||y==null)return x==null&&y==null?ranks.get(a.key)-ranks.get(b.key):x==null?1:-1;
    const cmp=typeof x==='string'?x.localeCompare(y,'en',{numeric:true}):x-y;
    return dir*cmp||ranks.get(a.key)-ranks.get(b.key);
  });
  return {ordered,ranks};
}
// Adjust actual SVG ink bounds, rather than estimating glyph width from text.
export function axisLabelOffset(box,w,h,pad=2){
  const fit=(start,size,limit)=>size>limit-2*pad?pad-start:
    start<pad?pad-start:start+size>limit-pad?limit-pad-start-size:0;
  return {dx:fit(box.x,box.width,w),dy:fit(box.y,box.height,h)};
}
// A cleared filter is distinct from All: both show every sector, but only
// All/Active/Clashes show the classification badges.
function sectorFilterPass(sec,filter){
  return filter==null||filter==='all'||filter==='active'&&sec.activeN>0||filter==='clashes'&&sec.regime==='clash';
}
function sectorTagText(sec,filter){
  return filter!=null&&sec.regime==='clash'?(sec.addN&&sec.redN?'CLASH':'HIGH RED'):null;
}
function breadthBreakdown(sec){
  if(!sec.activeN||!(sec.addN||sec.redN))return null;
  return node('span',{class:'breadth-split'},'(',
    sec.addN?span('b-add','+'+sec.addN):null,
    sec.addN&&sec.redN?' ':null,
    sec.redN?span('b-red','−'+sec.redN):null,')');
}
function selectSectorFilter(ui,search,filter){
  ui.filter=filter==='clear'?null:filter;
  if(filter==='clear'){ui.search='';search.value='';}
}
function ensureMasthead(host,setPalette){
  if(!document.getElementById('approved-pulse-mast-style'))document.head.append(node('style',{id:'approved-pulse-mast-style',text:approvedMastCSS}));
  // Inter is already served locally by the application's app.css.
  let control=document.getElementById('approved-pulse-palette');
  if(!control){
    control=node('div',{id:'approved-pulse-palette',role:'group','aria-label':'Colour palette'});
    for(const [key,label,col] of [['classic','01 · Classic Mint','#0D7A5F'],['cobalt','02 · Sovereign Cobalt','#2563EB']]){
      control.append(btn('palette-btn','',()=>activePaletteCallback?.(key),{'data-palette':key}));
      const b=control.lastChild;b.append(node('i',{style:{background:col}}),span('',label));
    }
    document.getElementById('mSearch')?.after(control);
  }
  activeHost=host;activePaletteCallback=setPalette;
  setPalette(host.dataset.palette);
}
if(typeof document!=='undefined')document.addEventListener('keydown',e=>{
  if(!activeHost?.isConnected||e.ctrlKey||e.metaKey||e.altKey)return;
  const focused=activeHost.shadowRoot?.activeElement||document.activeElement;
  if(focused?.matches('input,textarea,select,[contenteditable]'))return;
  const k=e.key.toLowerCase();
  if(k==='p'){e.preventDefault();e.stopPropagation();activePaletteCallback?.(activeHost.dataset.palette==='cobalt'?'classic':'cobalt');}
  else if(k==='d'){e.preventDefault();e.stopPropagation();document.getElementById('themeBtn')?.click();}
  else if(k==='/'){e.preventDefault();e.stopPropagation();activeHost.shadowRoot?.getElementById('sectorSearch')?.focus();}
},true);

/* OI by Sector in automatic live-follow (14 Dec 2026, Arhaan). While the dashboard follows today's newest scan,
   the sector panel shows the newest completed 15-minute scan whose readings are ready, never the forming slot.
   Completed = the server's scan.forming is false (an elapsed clock alone is not readiness). Ready = finite
   constituent observations (Unusual OI), or a usable result of the exact closed, non-rollover strategy run
   (Steady OI, which never borrows Unusual readiness). A manual selection, even of the latest scan, pins that scan
   by capture time until Resume Live, a day change or a window-mode change. Nothing here changes the shared as-of,
   hooks or other panels. */
const LIVE_FOLLOW={pin:null,intent:null};
export function liveFollowState(){return LIVE_FOLLOW;}
const SCAN_CONTROLS='#chips,#prevScan,#nextScan,#scanSlider,#tbScan,.mbar-t,#logBody',RESUME_CONTROLS='#liveBtn,.mlive';
/** A manual selection, stamped with the day and scan count it was made on. The next panel render consumes it, so it
 * needs no timer; a stamp that no longer matches (a new scan or another day arrived first) is discarded. */
function noteSelect(){const d=RD();LIVE_FOLLOW.intent={day:state.dayKey,T:d?.T};}
/** What a user event on app.js's own timeline controls means for the pin (mirrors app.js's handlers). */
export function scanIntent(e){
  const el=e.target;if(!el?.closest)return null;
  if(e.type==='keydown'){
    if(el.closest('input, textarea, select')||document.querySelector('.sheet.open'))return null;
    return e.key==='ArrowLeft'||e.key==='ArrowRight'||(e.key==='Home'||e.key==='End')&&el.closest('#chips')?'select':null;
  }
  return el.closest(RESUME_CONTROLS)?'resume':el.closest(SCAN_CONTROLS)?'select':null;
}
/* One read-only capture listener, the only way to tell a manual pick of the newest scan from following it: app.js
   handles a click on the newest chip and a click on Resume Live with the same setAsof(T-1, true), and a second click
   on the newest chip changes no state at all. It never stops, changes or replaces any event or shared handler. */
if(typeof document!=='undefined')for(const type of ['click','input','keydown'])document.addEventListener(type,e=>{
  const kind=scanIntent(e);
  if(kind==='resume'){LIVE_FOLLOW.pin=null;LIVE_FOLLOW.intent=null;}else if(kind==='select')noteSelect();
},true);
/** Newest completed (not forming), non-EOD scan of the selected scan's timeframe, at or before `selected`, that
 * ready(t) accepts; null while none is. Never a blind step back: a completed, ready selected scan is itself. */
export function sectorDisplayIndex(raw,selected,ready){
  const tf=raw.scans[selected]?.tf;
  for(let t=selected;t>=0;t--){const sc=raw.scans[t];if(sc&&!sc.eod&&!sc.forming&&sc.tf===tf&&sc.candles>=1&&ready(t))return t;}
  return null;
}

export function approvedPulse(a,later,{keyRows}){
  activeObserver?.disconnect();
  // The expanded Price chart survives a data render of Home (it reopens at once), never a visit to another tab.
  if(!activeHost?.isConnected)UI.priceOpen=false;
  const raw=RD(),selected=RA(),group=raw.groups.market[state.scope]||raw.groups.market.all;
  const tf=raw.scans[selected]?.tf||raw.tf,picks=winPicks(),picked=picks?new Set(picks):null;
  const selScan=raw.scans[selected],explicitPicks=!!picks&&picks===state.win.picks&&picks.length>0;
  const intent=LIVE_FOLLOW.intent;LIVE_FOLLOW.intent=null;
  if(intent&&intent.day===state.dayKey&&intent.T===raw.T&&selScan)LIVE_FOLLOW.pin={day:state.dayKey,time:selScan.time,mode:state.win.mode};
  // The pin is kept by capture time while following moves on (new scans, backfill shifting positions). It ends on
  // Resume Live, another day, a window-mode change, picked candles, a scan no longer stored, or a non-following move.
  let pin=LIVE_FOLLOW.pin,pinAt=pin?raw.scans.findIndex(sc=>sc.time===pin.time&&!sc.eod):-1;
  if(pin&&(pin.day!==state.dayKey||pin.mode!==state.win.mode||explicitPicks||pinAt<0||!state.follow&&pinAt!==selected)){LIVE_FOLLOW.pin=pin=null;pinAt=-1;}
  const pinned=!!pin&&pinAt!==selected;
  const autoLive=!!state.follow&&raw.date===state.meta?.today_ist&&selected===raw.T-1&&!!selScan&&!selScan.eod&&!explicitPicks&&!pin;
  const observed=t=>raw.stocks.some(m=>inScope(m)&&m.pres[t]&&isNum(m.d.add_new?.[t])&&isNum(m.d.red_new?.[t]));
  const ts=raw.scans.map((sc,t)=>t).filter(t=>t<=selected&&!raw.scans[t].eod&&raw.scans[t].tf===tf&&isNum(raw.xs[t]));
  const last=ts.at(-1),selectedData=gNow(mkt(),a),open=raw.open,close=raw.close;
  const read=t=>t>=0?st(group,t):{};
  const scan=t=>raw.scans[t]?.range||raw.scans[t]?.label||raw.scans[t]?.time||'—';
  const pts=ts.map(t=>({t,x:raw.xs[t],q:read(t)})),xs=pts.map(p=>p.x);
  const candles=indexCandles(raw.benchBy?.NIFTY,ts);
  if(UI.day!==state.dayKey){UI.day=state.dayKey;UI.expanded.steady.clear();UI.expanded.unusual.clear();state.oi.pulseSector=null;}
  const root=node('section',{class:'approved-pulse-host','aria-label':'Market vital signs and OI by sector'});
  root.dataset.palette=store.get('pulsePalette','cobalt')==='classic'?'classic':'cobalt';
  root.dataset.mode=document.documentElement.classList.contains('mp-dark')?'dark':'light';
  const shadow=root.attachShadow({mode:'open'});
  // Trusted, frozen markup: no market data is interpolated into HTML.
  const template=document.createElement('template');template.innerHTML=approvedMarkup;
  shadow.append(node('style',{text:approvedCSS}),template.content.cloneNode(true));
  const $=id=>shadow.getElementById(id);
  const body=$('syncStack'),ledger=$('sectorBody'),sectorScroll=$('sectorScroll'),search=$('sectorSearch');
  const bands=[{plot:$('plotMomentum')},{plot:$('plotParticipation')},{plot:$('plotPrice')},{plot:$('plotOiRvol')}];
  let geometry=[],hovered=null,gap=null,frame=0,currentRight=undefined;
  /* Expanded NIFTY 50 Price chart (owner, 15 Dec 2026), the Atlas expand pattern: the same #plotPrice element moves
     into a dialog of about 75% of the viewport and back. Its data, 15-minute interval, hover, click and arrow keys
     are the card's own, and opening it fetches nothing and adds no subscription or timer. A data render while it is
     open draws it again already open, with no animation. Close, Escape or the backdrop close it; focus returns to
     the expand button and the page to where it was. */
  const pricePlot=$('plotPrice'),priceCard=pricePlot.parentNode,priceHead=priceCard.querySelector('.card-head');
  const expandBtn=node('button',{type:'button',class:'fx price-expand','aria-haspopup':'dialog','aria-controls':'priceDlg','aria-expanded':'false','aria-label':'Expand the NIFTY 50 chart',title:'Expand the NIFTY 50 chart'});
  s('path',{d:'M9.5 2.5h4v4M6.5 13.5h-4v-4M13.5 2.5 9 7M2.5 13.5 7 9'},s('svg',{viewBox:'0 0 16 16','aria-hidden':'true'},expandBtn));
  const priceTitle=priceHead.querySelector('.card-title-wrap').cloneNode(true);priceTitle.setAttribute('id','priceDlgT');
  const priceX=node('button',{type:'button',class:'price-dlg-x','aria-label':'Close the expanded chart',text:'Close'});
  const priceBody=node('div',{class:'price-dlg-body'});
  const priceDlg=node('dialog',{id:'priceDlg',class:'price-dlg','aria-labelledby':'priceDlgT'},node('div',{class:'card-head price-dlg-head'},priceTitle,priceX),priceBody);
  /* The OI strip under the expanded chart only (owner, 15 Dec 2026): stock futures participation of the candle under
     the pointer, at rest the candle the guide rests on. Built once per render and only its text changes on hover. */
  const poiV=cls=>span('poi-v pulse-number'+(cls?' '+cls:''),'—');
  const poi={time:span('poi-time pulse-number','—'),chip:span('poi-chip',''),add:poiV('pos'),red:poiV('neg'),up:poiV(),med:poiV()};
  const poiItem=(label,v)=>node('span',{class:'poi-item'},span('poi-l',label),v);
  const priceOi=node('div',{class:'price-oi',role:'group','aria-label':'Stock futures OI for the candle in view'},
    node('span',{class:'poi-when'},poi.time,poi.chip),
    node('span',{class:'poi-group'},span('poi-cap','Stock futures OI · this candle'),poiItem('Added',poi.add),poiItem('Reduced',poi.red)),
    node('span',{class:'poi-group'},span('poi-cap','Since previous close'),poiItem('OI up',poi.up),poiItem('Median OI',poi.med)),
    node('span',{class:'mp-info-slot'},pulseInfo('price-oi-info','Stock futures OI under the chart',
      {p:['F&O ',{b:'stock futures'},' of the Home universe, not NIFTY futures. Each figure is the stored reading of the candle under the pointer, or of the candle the guide rests on; picked candles are never added together here.']},
      {ul:[[{b:'Added'},' / ',{b:'Reduced'},': stocks whose futures OI rose (fell) in this 15-minute candle by more than their average 15-minute addition (reduction) over the previous 19 sessions, as on the Participation card.'],
        [{b:'OI up'},': stocks whose futures OI is above the previous close, of those with a reading.'],
        [{b:'Median OI'},': the median change in futures OI since the previous close.']]},
      {p:[{b:'Forming'},': the candle is still open, so its figures can change. ',{b:'No scan'},': nothing is stored for this candle. A dash means no reading; 0 is a reading.']})));
  priceDlg.append(priceOi);
  let poiKey;
  function showOi(t){
    const key=gap!=null?'g'+gap:t;if(key===poiKey)return;poiKey=key;
    const r=oiReadout(raw,t,t==null?{}:read(t),gap,tf);
    const chip=r.kind==='gap'?'No scan':r.forming?'Forming':r.kind==='scan'&&!candles.has(t)?'No NIFTY candle':'';
    poi.time.textContent=r.range;poi.chip.textContent=chip;poi.chip.className='poi-chip'+(chip?' '+(r.forming?'forming':'gap'):'');
    poi.add.textContent=r.add==null?'—':'+'+r.add;poi.red.textContent=r.red==null?'—':'−'+r.red;
    poi.up.textContent=r.up==null?'—':r.up+'/'+r.n;poi.med.textContent=percent(r.med);
  }
  priceHead.append(expandBtn);shadow.append(priceDlg);
  let priceClosing=0;
  const priceBig=()=>pricePlot.parentNode===priceBody;
  function openPrice(again=false){
    if(priceDlg.open)return;
    if(!again)UI.priceScroll=window.scrollY;
    UI.priceOpen=true;priceDlg.classList.toggle('instant',again);
    priceBody.append(pricePlot);expandBtn.setAttribute('aria-expanded','true');
    priceDlg.showModal();pricePlot.focus({preventScroll:true});draw();
  }
  function closePrice(){
    if(!priceDlg.open||priceClosing)return;
    UI.priceOpen=false;
    if(window.matchMedia?.('(prefers-reduced-motion: reduce)').matches){priceDlg.close();return;}
    priceDlg.classList.add('closing');priceClosing=setTimeout(()=>priceDlg.close(),140);
  }
  function restorePrice(){
    clearTimeout(priceClosing);priceClosing=0;priceDlg.classList.remove('closing','instant');
    if(!root.isConnected)return;   // replaced by a newer render, which owns the chart now
    UI.priceOpen=false;priceCard.append(pricePlot);expandBtn.setAttribute('aria-expanded','false');
    hovered=null;gap=null;readings(null);draw();   // the sectors were not redrawn behind the dialog: sync them now
    expandBtn.focus({preventScroll:true});window.scrollTo({top:UI.priceScroll});
  }
  expandBtn.addEventListener('click',()=>openPrice());
  priceX.addEventListener('click',closePrice);
  priceDlg.addEventListener('cancel',e=>{e.preventDefault();closePrice();});
  priceDlg.addEventListener('close',restorePrice);
  priceDlg.addEventListener('click',e=>{if(e.target===priceDlg)closePrice();});   // the dimmed backdrop
  const cache=new Map();
  const sectorModel=t=>{const key=t??'selected';if(!cache.has(key))cache.set(key,pulseSectorDatasets(a,t));return cache.get(key);};
  const getPalette=key=>{
    root.dataset.palette=key;document.documentElement.dataset.pulsePalette=key;store.set('pulsePalette',key);
    document.getElementById('approved-pulse-palette')?.querySelectorAll('button').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.palette===key)));
  };
  search.value=UI.search;
  const modeSelect=node('select',{class:'mode-select','aria-label':'OI reading type',onchange:e=>{UI.mode=e.target.value;renderSectors(hovered);}});
  modeSelect.append(node('option',{value:'steady',text:'Steady OI'}),node('option',{value:'unusual',text:'Unusual OI'}));modeSelect.value=UI.mode;
  shadow.querySelector('.sector-actions').prepend(modeSelect);
  const cols=shadow.querySelector('.sector-col-head');
  const sortDefs=[
    ['rank','#','Original OI-share rank',1],
    ['sector','Sector','Sector code, alphabetical',1],
    ['share','OI Share','Share of mapped stocks flagged by the selected OI model (not a share of aggregate OI capital)',-1],
    ['breadth','Breadth','Number of distinct flagged stocks',-1],
    ['trend','OI Trend','Net addition minus reduction count, divided by mapped constituents (not net OI capital)',-1],
    ['constituents','Top Constituents','Highest qualifying score (Steady OI) or unusual event count (Unusual OI)',-1],
  ];
  const sortButtons=sortDefs.map(([key,label,description,initial],i)=>{
    const cell=cols.children[i];
    cell.removeAttribute('style');cell.classList.remove('col-right');
    const button=btn('sector-sort-btn','',()=>{
      UI.sort={key,dir:UI.sort.key===key?-UI.sort.dir:initial};
      renderSectors(hovered);sectorScroll.scrollTop=0;
    },{title:description});
    button.append(span('sort-label',label),span('sort-arrow','↕'));
    cell.replaceChildren(button);return button;
  });
  function syncSort(){
    sortButtons.forEach((button,i)=>{
      const [key,label,description]=sortDefs[i],on=UI.sort.key===key;
      const direction=UI.sort.dir===1?'ascending':'descending';
      button.setAttribute('aria-pressed',String(on));
      button.setAttribute('aria-label',label+': '+description+(on?' · sorted '+direction+'; activate to reverse':' · activate to sort'));
      button.lastChild.textContent=on?(UI.sort.dir===1?'↑':'↓'):'↕';
    });
  }
  const key=shadow.querySelector('.key-popover');
  key.replaceChildren(span('key-pop-title','Signal encoding'),
    node('div',{class:'key-pop-row'},span('lg-sq',''), 'Green · OI addition'),
    node('div',{class:'key-pop-row'},span('lg-sq',''), 'Red · OI reduction'),
    node('div',{class:'key-pop-row'},span('c-outlier',''),'Orange dot · existing extreme-outlier flag'),
    node('div',{class:'key-pop-row'},'Hatched · silent; grey · unavailable'),
    node('div',{class:'key-pop-row'},'Share and breadth count distinct flagged stocks.'));
  const sw=key.querySelectorAll('.lg-sq');sw[0].style.background=up;sw[1].style.background=down;
  $('pdInfoSlot').replaceChildren(pulseInfo('pd-strip-info','Previous-day levels',
    {ul:[[{b:'PDH'},' closed above the previous day\u2019s high.'],[{b:'PDV'},' closed above the previous day\u2019s VWAP.'],[{b:'PDL'},' closed at or below the previous day\u2019s low.'],[{b:'RVOL'},' relative volume above '+cfg().rvol_active+': busier than usual for this time of day.']]},
    {h:'Reading the numbers'},
    {p:['The percentage is the ',{u:'share of valid readings'},' that qualify. The bracket is the change in the ',{b:'number'},' of qualifying stocks since the previous comparable reading.']},
    {p:[{b:'n/c'},' means not comparable: the count of valid readings moved by more than 10%.']},
    {p:['Select a label to open the qualifying stocks. Hover an item for its counts.']}));
  $('footInfoSlot').replaceChildren(pulseInfo('pulse-chart-help','Using the charts',
    {ul:[['Hover a chart to scrub through the session.'],['Click a candle to select that reading.'],[{k:'\u2190'},' ',{k:'\u2192'},' step between readings when a chart has focus.'],[{k:'Esc'},' returns to the live reading.']]},
    {p:['With candles picked, the curves still show the whole session for context.']},
    {h:'Price card'},{ul:[[{b:'Candles'},': NIFTY 50\u2019s own 15-minute open, high, low and close, as % of its previous close.'],
      ['A reading without all four prices or a previous close draws no candle. The right-hand tag is the last candle\u2019s close.'],
      ['Expanded: the strip under the chart reads stock futures OI for the candle under the pointer; its (i) explains each figure.']]}));
  const setText=(id,text)=>{const el=$(id);el.textContent=text??'';applyPulseNumbers(el);};
  function badge(id,text,tone='neutral'){const el=$(id);el.className='status-chip mono '+tone;setText(id,text);}
  function structural(t,q){
    const prev=t==null?null:read(t-1);
    const rows=t==null?keyRows(a):[['PDH','ABOVE','pdh','pdh',1],['PDV','ABOVE','vwap','pdv',1],['PDL','BELOW','pdl','pdl',-1],['RVOL','ABOVE '+cfg().rvol_active,'rvol','rvol',0]].map(([ac,label,k,vf,good])=>({ac,label,k:q[k+'_k'],n:q[k+'_n'],pk:prev[k+'_k'],pn:prev[k+'_n'],vf,good}));
    $('pdItems').replaceChildren(...pdItems(rows).map(r=>{
      const clickable=t==null&&r.k>0&&vfOk(r.vf)&&isNum(vfCount(r.vf));
      const full=r.ac+' '+r.label,detail=n(r.k)+' of '+n(r.n)+' valid'+(r.was==null?'':' · previous '+n(r.pk)+' of '+n(r.pn))+(r.pill==='n/c'?' · not comparable':'');
      const label=clickable?btn('pd-label',r.ac,()=>openVital(r.vf),{title:full+' · open qualifying stocks','aria-label':full+', open qualifying stocks'}):span('pd-label',r.ac,full);
      return node('div',{class:'pd-item',role:'group','aria-label':full+': '+r.pct+', change '+r.pill+'. '+detail,title:full+' · '+detail},
        label,span('pd-value mono',r.pct),span('pd-delta mono '+r.tone,'('+r.pill+')'));
    }));
    applyPulseNumbers($('pdItems'));
  }
  function mark(t){
    for(const g of geometry){
      if(!g)continue;
      const m=g.cap&&gap!=null?gap:t==null?null:raw.xs[t];   // a gap moves only the expanded chart's guide
      g.cursor.setAttribute('visibility',m==null?'hidden':'visible');
      if(m!=null){const x=g.at(m);g.cursor.setAttribute('x1',x);g.cursor.setAttribute('x2',x);}
      if(g.cap){g.cap.setAttribute('visibility',m==null?'hidden':'visible');
        if(m!=null){g.cap.setAttribute('transform','translate('+Math.max(24,Math.min(g.w-24,g.at(m)))+','+(g.H-9)+')');g.cap.lastChild.textContent=hhmm(m);}}
      // Hover is alignment only: never dim other candles or obscure the plots.
      for(const [i,b] of g.bars)b.style.opacity=picked&&!picked.has(i)?'.28':'1';
    }
    if(priceBig())showOi(t);
  }

  function draw(){
    if(!root.isConnected)return;
    geometry=bands.map(({plot},index)=>{const k=index+1;
      const w=plot.clientWidth,H=plot.clientHeight;if(w<=PL+PR||H<20)return null;
      const x=t=>slotPixel(raw.xs[t],open,close,w,tf,PL,PR),pitch=(w-PL-PR)*tf/Math.max(tf,close-open),top=12,bottom=H-(k===4||k===3&&priceBig()?24:12),ht=Math.max(1,bottom-top);
      const svg=s('svg',{class:'plot-svg',width:w,height:H,viewBox:'0 0 '+w+' '+H,'aria-hidden':'true'}),el=(tag,attrs)=>s(tag,attrs,svg);
      if(!pts.length){el('text',{x:w/2,y:H/2,'text-anchor':'middle',fill:muted,'font-size':12,text:'Intraday readings unavailable'});plot.replaceChildren(svg);return null;}
      const text=(xx,yy,txt,col=muted,anchor='end')=>el('text',{x:xx,y:yy,fill:col,class:'pulse-axis-number','dominant-baseline':'central','text-anchor':anchor,text:txt});
      const grid=(y,label,zero=false)=>{el('line',{x1:PL,x2:w-PR,y1:y,y2:y,stroke:zero?'var(--p-zero)':'var(--p-grid)','stroke-dasharray':zero?'3 3':null});if(label!=null)text(PL-5,y,label);};
      const scale=(lo,hi)=>z=>bottom-(z-lo)/(hi-lo)*ht;
      const series=(field,y,col,width=1.6)=>{const pairs=pts.map(p=>{const z=field(p.q);return isNum(z)?[x(p.t),y(z)]:null;});for(const seg of lineSegments(pairs,xs,tf)){if(seg.length===1){el('circle',{cx:seg[0][0],cy:seg[0][1],r:1.5,fill:col});continue;}el('polyline',{points:seg.map(p=>p.join(',')).join(' '),fill:'none',stroke:col,'stroke-width':width,'stroke-linejoin':'round','stroke-linecap':'round'});}};
      const bars=[];
      if(k===1||k===2){
        const fields=k===1?['i_up','i_down']:['add_new','red_new'];
        const max=Math.max(1,...pts.flatMap(p=>fields.map(key=>isNum(p.q[key])?p.q[key]:0))),step=max>100?25:5,hi=Math.max(2,Math.ceil(max*1.12/step)*step),y=scale(k===1?-hi:0,hi),base=y(0);
        if(k===1){grid(y(hi),hi);grid(base,'0',true);grid(y(-hi),-hi);}else{grid(y(hi),hi);grid(y(hi/2),fmt(hi/2,1));grid(base,'0',true);}
        pts.forEach(p=>{if(k===1&&!p.q.i_n)return;if(k===2&&!(raw.scans[p.t].candles>0))return;const b=s('g',{},svg);bars.push([p.t,b]);const W=pitch*(k===1?.62:.74);
          fields.forEach((key,j)=>{const z=p.q[key];if(!isNum(z)||z<=0)return;const target=y(k===1&&j===1?-z:z);s('rect',{x:k===1?x(p.t)-W/2:x(p.t)+(j===0?-W/2:0),y:Math.min(base,target),width:k===1?W:W/2,height:Math.abs(base-target),fill:j?down:up},b);});
        });
      }else if(k===3){
        // Compact Price card: NIFTY 50's own 15-minute OHLC candles only (owner, 15 Dec 2026), drawn like the stock-detail
        // price pane: faint hour verticals, a few round levels on the left, the last close tagged on the right axis.
        // The scale comes from the candles alone. No other series is drawn here; a day without candles says so.
        const vals=[...candles.values()].flatMap(k=>[k.h,k.l]).filter(isNum);
        if(!vals.length){el('text',{x:w/2,y:H/2,'text-anchor':'middle',fill:muted,'font-size':12,text:'NIFTY 50 15-minute candles unavailable'});plot.replaceChildren(svg);return null;}
        const lo0=Math.min(0,...vals),hi0=Math.max(0,...vals),span0=Math.max(.2,hi0-lo0);
        const step=niceStep(span0/3),lo=Math.floor((lo0-span0*.06)/step)*step,hi=Math.ceil((hi0+span0*.06)/step)*step,y=scale(lo,hi);
        for(let t=Math.ceil(open/60)*60;t<close;t+=60){const xx=PL+(t-open)/(close-open)*(w-PL-PR);el('line',{x1:xx,x2:xx,y1:top,y2:bottom,stroke:'var(--p-grid)','stroke-opacity':.7});}
        for(let z=lo;z<=hi+step/2;z+=step)grid(y(z),fmt(Math.abs(z)<1e-9?0:z,step<.1?2:1)+'%',Math.abs(z)<1e-9);
        const W=Math.max(1,pitch*.62);
        for(const p of pts){const k=candles.get(p.t);if(!k)continue;const cx=x(p.t),col=k.up?CUP:CDN,b=s('g',{class:'idx-candle'},svg);
          s('line',{x1:cx,x2:cx,y1:y(k.h),y2:y(k.l),stroke:col,'stroke-width':1},b);
          const y1=y(Math.max(k.o,k.c)),y2=y(Math.min(k.o,k.c));s('rect',{x:cx-W/2,y:y1,width:W,height:Math.max(1,y2-y1),fill:col},b);}
        const lastK=[...pts].reverse().map(p=>candles.get(p.t)).find(Boolean);
        if(lastK){const yy=Math.max(top+7,Math.min(bottom-7,y(lastK.c))),col=lastK.up?CUP:CDN,tagV=lastK.c;
          el('rect',{x:w-PR+2,y:yy-8,width:PR-4,height:16,rx:2,fill:col});
          el('text',{x:w-PR/2,y:yy,fill:'#fff','font-weight':600,class:'pulse-axis-number price-tag','dominant-baseline':'central','text-anchor':'middle',text:fmt(tagV,2)});}
        if(priceBig()){const hourStep=60*Math.max(1,Math.ceil(38*(close-open)/(60*(w-PL-PR))));
          for(let t=Math.ceil(open/60)*60;t<close;t+=hourStep)text(PL+(t-open)/(close-open)*(w-PL-PR),H-9,hhmm(t),muted,'middle');}
      }else{
        const max=Math.max(.25,...pts.map(p=>p.q.oi_med).filter(isNum).map(Math.abs)),bound=Math.ceil(max*1.12*4)/4,y=scale(-bound,bound);
        const rvals=pts.map(p=>p.q.rvol_med).filter(isNum).map(v=>v/100),rlo=Math.max(0,Math.floor(Math.min(1,...rvals)*2)/2-.25),rhi=Math.ceil(Math.max(1,...rvals)*2)/2+.25,yr=scale(rlo,rhi);
        [-bound,0,bound].forEach(z=>grid(y(z),fmt(z,2)+'%',z===0));
        [rlo,(rlo+rhi)/2,rhi].forEach(z=>text(w-PR+3,yr(z),fmt(z,1)+'×',rv,'start'));
        el('line',{x1:PL,x2:w-PR,y1:yr(1),y2:yr(1),stroke:rv,'stroke-opacity':.25,'stroke-dasharray':'2 3'});
        const getRV=q=>isNum(q.rvol_med)?q.rvol_med/100:null;
        series(getRV,yr,rv,1.75);series(q=>q.oi_med,y,oi,2);
        const hourStep=60*Math.max(1,Math.ceil(38*(close-open)/(60*(w-PL-PR))));
        for(let t=Math.ceil(open/60)*60;t<close;t+=hourStep){text(PL+(t-open)/(close-open)*(w-PL-PR),H-9,hhmm(t),muted,'middle');}
      }
      const cursor=el('line',{class:'plot-alignment-guide',x1:0,x2:0,y1:top,y2:bottom,visibility:'hidden','aria-hidden':'true'});
      // Expanded chart only: the candle's start time in a capsule on the time axis, under the guide.
      const cap=k===3&&priceBig()?el('g',{class:'price-time-cap',visibility:'hidden'}):null;
      if(cap){s('rect',{x:-23,y:-8,width:46,height:16,rx:3},cap);s('text',{x:0,y:0,'text-anchor':'middle','dominant-baseline':'central'},cap);}
      plot.replaceChildren(svg);
      // The SVG is now connected and its actual glyph boxes are measurable.
      // Keep all axis ink inside the plot, even with different font metrics.
      const labels=[...svg.querySelectorAll('.pulse-axis-number')];
      const offsets=labels.map(label=>axisLabelOffset(label.getBBox(),w,H));
      labels.forEach((label,i)=>{
        const {dx,dy}=offsets[i];
        if(dx)label.setAttribute('x',Number(label.getAttribute('x'))+dx);
        if(dy)label.setAttribute('y',Number(label.getAttribute('y'))+dy);
      });
      return{x,at:m=>slotPixel(m,open,close,w,tf,PL,PR),w,H,cap,cursor,bars};
    });mark(hovered??last);
  }



  // The previous dashboard's stock drill-downs remain available on live/selected readings.
  for(const [id,vf] of [['lgRose','rose'],['lgFell','fell'],['lgAdded','add'],['lgReduced','red'],['lgOiUp','oiup'],['lgOi','oimed']]){
    const el=$(id);
    const act=()=>{if(hovered==null&&vfOk(vf)&&isNum(vfCount(vf))&&vfCount(vf)>0)openVital(vf);};
    el.addEventListener('click',act);el.addEventListener('keydown',e=>{if(e.key==='Enter'||e.key===' '){e.preventDefault();act();}});
  }

  function readings(t){
    const q=t==null?selectedData:read(t),i=t??selected,sc=raw.scans[i];
    const impulse=q.i_n?q.i_up/q.i_n:null,vcfg=cfg().vitals||{},net=isNum(q.add_new)&&isNum(q.red_new)?q.add_new-q.red_new:null;
    const mom=t==null?vitals(a).find(r=>r.key==='mom')?.status:impulse==null?'Unavailable':impulse>=vcfg.momentum_up_share?'Rising':impulse<=vcfg.momentum_down_share?'Falling':'Flat';
    let run=t==null?intervalStreak(mkt(),a):0;
    if(t!=null){let prev=0;for(let j=t;j>=0;j--){const z=read(j);if(!z.i_n||j<t&&raw.xs[j+1]-raw.xs[j]!==tf)break;const sg=Math.sign(z.i_up-z.i_down);if(!sg||prev&&sg!==prev)break;prev=sg;run+=sg;}}
    badge('momBadge',mom||'Unavailable',mom==='Rising'?'pos':mom==='Falling'?'neg':'neutral');
    setText('lgRose',q.i_n?n(q.i_up):'—');setText('lgFell',q.i_n?n(q.i_down):'—');
    setText('lgAD',isNum(q.ad)?fmt(q.ad,2):'—');$('lgAD').title='Session advancing stocks ÷ declining stocks (existing dashboard A/D ratio)';
    setText('lgStreak',run?Math.abs(run)+(run>0?'▲':'▼')+' IN A ROW':'—');
    badge('partBadge',net==null?'Unavailable':'Net '+sign(net),hue(net));
    setText('lgAdded',isNum(q.add_new)?'+'+q.add_new:'—');setText('lgReduced',isNum(q.red_new)?'−'+q.red_new:'—');
    setText('lgOiUp',n(q.oi_up)+'/'+n(q.oi_n));
    badge('convBadge',sc?.label||sc?.time||'—');
    setText('lgOi',percent(q.oi_med));setText('lgRvol',isNum(q.rvol_med)?fmt(q.rvol_med/100,2)+'×':'—');
    setText('locBadge',n(raw.stocks.filter(m=>inScope(m)).length)+(state.scope==='fo'?' F&O':' stocks'));
    for(const [id,vf] of [['lgRose','rose'],['lgFell','fell'],['lgAdded','add'],['lgReduced','red'],['lgOiUp','oiup'],['lgOi','oimed']]){
      const el=$(id),enabled=t==null&&vfOk(vf)&&isNum(vfCount(vf))&&vfCount(vf)>0;
      el.tabIndex=enabled?0:-1;el.style.cursor=enabled?'pointer':'';
      if(enabled){el.setAttribute('role','button');el.title='Open qualifying stocks';}else{el.removeAttribute('role');el.removeAttribute('title');}
    }
    structural(t,q);mark(t??last);
    setText('footerStatus',t!=null?'Preview · '+scan(t):picked?'Snapshot · '+picked.size+' picked':scan(i));
    if(currentRight!==t&&!priceDlg.open){renderSectors(t);currentRight=t;}   // hidden behind the expanded chart: skipped
  }
  function stockValue(c,t,field){
    const m=raw.stockBy[c.sym];return m&&m.pres?.[t]?val(m,field,t):null;
  }
  function token(c,mode,dir){
    const el=btn('c-token '+dir,'',e=>{e.stopPropagation();openShown(c.sym);},{title:c.sym+' · '+(mode==='steady'?'Score ':'Unusual events ')+scoreText(c,mode),'aria-label':'Open '+c.sym});
    el.append(span('c-sym',c.sym),span('c-suf mono',scoreText(c,mode)));if(c.isCrown)el.append(span('c-outlier','', 'Existing extreme outlier'));return el;
  }
  function track(sec){
    const el=node('div',{class:'trend-track',role:'img','aria-label':'Added '+sec.addN+'; reduced '+sec.redN+'; silent '+sec.silentN+'; unavailable '+sec.unknownN});
    const reds=new Map(sec.reduced.map(c=>[c.sym,c])),dual=new Set();
    for(const c of sec.added){
      const r=reds.get(c.sym);
      if(r){dual.add(c.sym);el.append(node('span',{class:'trend-slot'+(c.isCrown||r.isCrown?' outlier':''),title:c.sym+' · both directions'},node('i',{class:'add'}),node('i',{class:'red'})));}
      else el.append(span('trend-slot add'+(c.isCrown?' outlier':''),'',c.sym+' · addition'));
    }
    for(const [count,type] of [[sec.silentN,'silent'],[sec.unknownN,'unknown']])for(let j=0;j<count;j++)el.append(span('trend-slot '+type,'',type==='silent'?'Silent constituent':'Unavailable constituent'));
    for(const r of [...sec.reduced].reverse())if(!dual.has(r.sym))el.append(span('trend-slot red'+(r.isCrown?' outlier':''),'',r.sym+' · reduction'));
    return el;
  }
  function pane(sec,list,mode,dir,t,model){
    const positive=dir==='pos',label=positive?'OI Additions':'OI Reductions (Unwinding)',available=mode==='unusual'?sec.unknownN<sec.denom:positive?model.available:model.highReady;
    const head=node('div',{class:'rd-pane-head'},node('span',{class:'rd-pane-title '+dir},node('i',{class:'lg-sq',style:{background:positive?'#0B8A76':'#D93855'}}),label),span('rd-pane-count mono',available?list.length+' constituent'+(list.length===1?'':'s'):'Unavailable'));
    if(!list.length)return node('div',{class:'rd-pane '+(positive?'pos-pane':'neg-pane')},head,node('div',{class:'rd-empty',text:!available?'Reading unavailable':positive?'No qualifying OI additions':'No qualifying OI reductions'}));
    const headings=node('div',{class:'rd-item rd-item-head'},span('','#'),span('','Constituent'),span('','Price %'),span('','Net OI %'),span('',mode==='steady'?'Score':'Events'));
    const rows=list.map((c,i)=>{
      const px=stockValue(c,t,'price_pct'),net=stockValue(c,t,'oi_pct'),m=raw.stockBy[c.sym];
      const stock=btn('rd-stock-sym',c.sym,()=>openShown(c.sym),{title:'Open '+c.sym});if(c.isCrown)stock.append(span('c-outlier',''));
      return node('li',{class:'rd-item'},span('rd-idx mono',(i+1)+'.'),node('div',{class:'rd-stock'},stock,span('rd-stock-name',m?.desc||m?.industry||'',m?.desc)),
        span('rd-metric mono '+hue(px),percent(px)),span('rd-metric mono '+hue(net),percent(net)),span('rd-score-tag '+dir+' mono',scoreText(c,mode)));
    });
    return node('div',{class:'rd-pane '+(positive?'pos-pane':'neg-pane')},head,headings,node('ol',{class:'rd-list'},rows));
  }
  // One displayed index for the sector tag, scope, model, drill-down rows and stock links.
  const sameDay=String(state.dayKey||'').split('|')[1]||raw.date;
  function steadyState(){
    const R=sessionLiveRun(),runs=[...(R.history||[]),R.live].filter(r=>r&&r.as_of===sameDay);
    // A present payload counts only when it holds at least one usable, non-provisional constituent score.
    const usable=new Set(runs.filter(r=>!r.roll_window&&(r.steady||[]).some(q=>q.usable_candles>0&&!q.provisional)).map(r=>r.scan_time));
    return {R,usable,roll:runs.some(r=>r.roll_window)};
  }
  function sectorView(t){
    const keep=()=>picked?'Snapshot · '+picked.size+' picked':scan(selected);
    if(t!=null)return {index:t,model:sectorModel(t),tag:scan(t)};
    if(pinned)return {index:pinAt,model:{...sectorModel(pinAt),unusualScope:scan(pinAt)+' candle · pinned'},tag:scan(pinAt)+' · pinned'};
    if(!autoLive)return {index:selected,model:sectorModel(null),tag:keep()};
    const at=i=>sectorModel(i===selected?null:i);
    let index,summary,note;
    if(UI.mode==='steady'){
      // Steady waits for its own exact result; it never falls back to Unusual readiness.
      const {R,usable,roll}=steadyState();
      index=sectorDisplayIndex(raw,selected,i=>usable.has(raw.scans[i].time)&&at(i).available);
      summary='Waiting for the first completed scan with a usable steady OI result';
      note=!R.ready?(R.error?'Strategy run unavailable: '+R.error:'Loading steady OI…'):roll?'Rollover session: steady OI is not trusted.':'No completed scan of today has a usable steady OI result yet. Steady OI appears once one does.';
    }else{
      index=sectorDisplayIndex(raw,selected,observed);
      summary='Waiting for the first completed '+selScan.tf+'-minute scan of today';
      note=selScan.forming?'The '+scan(selected)+' candle is still forming. Sectors appear once a completed scan has readings.':'No completed scan has readings yet. Sectors appear once one does.';
    }
    if(index==null)return {index:null,waiting:true,tag:'Waiting',summary,note};
    if(index===selected)return {index,model:sectorModel(null),tag:keep()};
    return {index,model:{...sectorModel(index),unusualScope:scan(index)+' candle · latest completed'},tag:scan(index)};
  }
  // Stock links open the scan the panel shows. Following the newest scan would add live=1, which opens the forming
  // window, so a displayed scan other than the followed one gets its own day and capture instead.
  let shownAt=null;
  function openShown(sym){
    const t=shownAt,followLink=state.follow&&selected===raw.T-1&&!picks;
    if(t==null||t===selected&&!followLink)return openStock(sym);
    const href=linkTo('stock',{sym}),j=href.indexOf('?',href.indexOf('#')),q=new URLSearchParams(j<0?'':href.slice(j+1));
    q.delete('live');q.set('at',raw.scans[t].time);
    if(state.win.mode==='snap'){q.set('w','snap');q.set('p',raw.scans[t].time);}else{q.delete('w');q.delete('p');}
    const w=window.open((j<0?href:href.slice(0,j))+'?'+q.toString().replace(/%7C/gi,'|').replace(/%3A/gi,':').replace(/%2C/gi,','),'_blank');
    if(w){try{w.opener=null;}catch(err){/* cross-origin */}}
  }
  function renderSectors(t){
    const mode=UI.mode,view=sectorView(t),model=view.model,q=UI.search.trim().toLowerCase(),set=UI.expanded[mode],at=view.index;shownAt=at;
    setText('sectorCandleTag',view.tag);
    const {ordered:all,ranks}=view.waiting?{ordered:[],ranks:new Map()}:sortPulseSectors(model[mode],UI.sort.key,UI.sort.dir,mode);
    syncSort();
    const matches=s=>!q||[s.name,s.code,...s.all.map(c=>c.sym)].some(x=>String(x).toLowerCase().includes(q));
    const list=all.filter(s=>matches(s)&&sectorFilterPass(s,UI.filter));
    const expandable=list.filter(s=>s.activeN>0);
    const syncExpand=()=>{$('expandAllBtn').textContent=expandable.length&&expandable.every(s=>set.has(s.key))?'Collapse all':'Expand all';$('expandAllBtn').disabled=!expandable.length;};
    const oldTop=sectorScroll.scrollTop;
    const active=all.filter(s=>s.activeN>0).length;
    setText('sectorSummarySub',view.waiting?view.summary:mode==='steady'&&!model.available?(model.steadyMessage||'Steady OI unavailable at this reading'):active+' of '+all.length+' sectors active · '+(mode==='steady'?model.steadyScope:model.unusualScope));
    const build=(sec,i)=>{
      const quiet=!sec.activeN;let opened=!quiet&&set.has(sec.key);
      const block=node('div',{class:'sector-item'+(quiet?' quiet':'')+(opened?' expanded':''),'data-code':sec.key});
      const row=node('div',{class:'sector-row sector-grid-cols',role:'group','aria-label':sec.name+' · '+n(sec.pct)+'% · '+sec.activeN+'/'+sec.denom});
      const trigger=btn('expand-trigger','',e=>{e.stopPropagation();toggle();},{'aria-label':'Toggle '+sec.name+' breakdown','aria-expanded':String(opened)});
      const svg=s('svg',{width:13,height:13,viewBox:'0 0 24 24',fill:'none',stroke:'currentColor','stroke-width':2.2,'stroke-linecap':'round','stroke-linejoin':'round'});s('polyline',{points:'6 9 12 15 18 9'},svg);trigger.append(svg);
      const tag=sectorTagText(sec,UI.filter);
      const name=node('div',{class:'sec-id-cell'},node('div',{class:'sec-code-line'},span('sec-code',String(sec.code).toUpperCase()),tag?span('clash-tag',tag):null),span('sec-name',sec.name,sec.name));
      const frac=node('span',{class:'breadth-frac'},sec.pct==null?'—':String(sec.activeN),span('','/'+sec.denom));
      const breadth=node('div',{class:'breadth-cell mono'},frac,' ',breadthBreakdown(sec));
      const lead=node('div',{class:'constituents-cell'});
      if(quiet)lead.append(span('quiet-note',sec.pct==null?'Reading unavailable':'Quiet in this reading'));
      else{
        const add=sec.added.slice(0,sec.redN?2:3),red=sec.reduced.slice(0,2),remaining=sec.all.length-add.length-red.length;
        lead.append(...add.map(c=>token(c,mode,'pos')),...(add.length&&red.length?[span('c-divider','')]:[]),...red.map(c=>token(c,mode,'neg')));
        if(remaining>0)lead.append(btn('c-more mono','+'+remaining,e=>{e.stopPropagation();if(!opened)toggle();},{title:'Show all remaining signals'}));
      }
      row.append(span('rank-num mono',ranks.get(sec.key)),name,span('oi-share-val mono',sec.pct==null?'—':sec.pct+'%'),breadth,track(sec),lead,quiet?node('div'):trigger);
      block.append(row);
      if(quiet)return block;
      const close=btn('rd-close-btn','Collapse ×',()=>{if(opened)toggle();trigger.focus();});
      const filter=btn('rd-close-btn',state.oi.pulseSector===sec.key?'Clear pattern filter':'Filter patterns',()=>{state.oi.pulseSector=state.oi.pulseSector===sec.key?null:sec.key;hooks.render();},{title:'Filter existing OI pattern cards below to this sector'});
      const hd=node('div',{class:'rd-header'},node('div',{class:'rd-title-group'},span('rd-sector-name',sec.code+' · '+sec.name),span('rd-meta-pill add mono','+'+sec.addN+' Added'),span('rd-meta-pill red mono','−'+sec.redN+' Reduced'),span('rd-meta-pill silent mono',sec.silentN+' Silent'),sec.unknownN?span('rd-meta-pill silent mono',sec.unknownN+' Unavailable'):null),node('div',{style:{display:'flex',gap:'5px'}},filter,close));
      const drawer=node('div',{class:'rolldown-shell'},node('div',{class:'rolldown-inner'},node('div',{class:'rolldown-card'},hd,node('div',{class:'rd-columns'},pane(sec,sec.added,mode,'pos',at,model),pane(sec,sec.reduced,mode,'neg',at,model)))));
      drawer.inert=!opened;block.append(drawer);
      function toggle(){opened=!opened;if(opened)set.add(sec.key);else set.delete(sec.key);block.classList.toggle('expanded',opened);trigger.setAttribute('aria-expanded',String(opened));drawer.inert=!opened;syncExpand();}
      row.addEventListener('click',e=>{if(!e.target.closest('button'))toggle();});return block;
    };
    ledger.replaceChildren(...list.map(build));
    if(!list.length)ledger.append(node('p',{class:'quiet-note',style:{padding:'16px'},text:view.waiting?view.note:'No sectors match this filter.'}));
    applyPulseNumbers(ledger);
    sectorScroll.scrollTop=oldTop;
    $('expandAllBtn').onclick=()=>{const collapse=expandable.every(s=>set.has(s.key));for(const sec of expandable){if(collapse)set.delete(sec.key);else set.add(sec.key);}renderSectors(t);};
    shadow.querySelectorAll('.f-pill').forEach(b=>{
      const selected=b.dataset.filter===UI.filter;
      b.classList.toggle('active',selected);
      if(b.dataset.filter==='clear')b.removeAttribute('aria-pressed');
      else b.setAttribute('aria-pressed',String(selected));
    });
    syncExpand();
  }
  search.addEventListener('input',e=>{UI.search=e.target.value;renderSectors(hovered);});
  shadow.querySelectorAll('.f-pill').forEach(b=>b.addEventListener('click',()=>{selectSectorFilter(UI,search,b.dataset.filter);renderSectors(hovered);}));
  function nearest(e){if(!ts.length)return null;const rect=e.currentTarget.getBoundingClientRect(),pos=e.clientX-rect.left;return ts.reduce((best,t)=>Math.abs(slotPixel(raw.xs[t],open,close,rect.width,tf,PL,PR)-pos)<Math.abs(slotPixel(raw.xs[best],open,close,rect.width,tf,PL,PR)-pos)?t:best,ts[0]);}
  const gapUnder=e=>{if(e.currentTarget!==pricePlot||!priceBig())return null;const r=e.currentTarget.getBoundingClientRect();return gapAt(slotAt(e.clientX-r.left,r.width,open,close,tf),ts,raw.xs);};
  for(const {plot} of bands){
    plot.tabIndex=0;plot.setAttribute('aria-label','Time-series chart; use arrow keys to select a candle.');
    plot.addEventListener('pointermove',e=>{const t=nearest(e),g=gapUnder(e);if(t===hovered&&g===gap)return;hovered=t;gap=g;if(!frame)frame=requestAnimationFrame(()=>{frame=0;if(root.isConnected)readings(hovered);});});
    plot.addEventListener('click',e=>{const t=nearest(e);if(t!=null&&gapUnder(e)==null){noteSelect();hooks.setAsof(t);}});
    plot.addEventListener('keydown',e=>{if(!['ArrowLeft','ArrowRight','Escape'].includes(e.key))return;if(e.key==='Escape'&&plot===pricePlot&&priceDlg.open){e.preventDefault();e.stopPropagation();closePrice();return;}e.preventDefault();e.stopPropagation();if(e.key==='Escape'){hovered=null;gap=null;readings(null);return;}const left=e.key==='ArrowLeft',i=ts.indexOf(hovered??last),t=gap!=null?(left?ts.findLast(u=>raw.xs[u]<gap):ts.find(u=>raw.xs[u]>gap)):ts[Math.max(0,Math.min(ts.length-1,i+(left?-1:1)))];/* from an empty slot: the candle on that side */if(t!=null){noteSelect();hooks.setAsof(t);}});
  }
  for(const area of [body,priceBody])area.addEventListener('pointerleave',()=>{hovered=null;gap=null;if(frame){cancelAnimationFrame(frame);frame=0;}if(root.isConnected)readings(null);});
  const popOpen=()=>{if(priceDlg.open)return true;try{return !!shadow.querySelector(':popover-open');}catch{return false;}};   // the expanded chart closes itself on Escape
  shadow.addEventListener('keydown',e=>{if(e.key==='Escape'&&!popOpen()){hovered=null;gap=null;UI.search='';search.value='';readings(null);renderSectors(null);}});
  applyPulseNumbers(shadow);
  readings(null);
  later.push(()=>{
    ensureMasthead(root,getPalette);draw();
    if(typeof ResizeObserver!=='undefined'){activeObserver=new ResizeObserver(()=>{if(root.isConnected)draw();});for(const {plot} of bands)activeObserver.observe(plot);}
    if(UI.priceOpen)openPrice(true);
  });
  return root;
}
