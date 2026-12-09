// Native Hybrid V2 presentation. All data comes from the existing stored day.
import {state,store,RD,RA,winPicks,mkt,gNow,st,cfg,isNum,fmtSigned,fmt,hhmm,vitals,intervalStreak,h,hooks} from './core.js';
import {s} from './util.js';
import {openVital} from './links.js';
const PL=36,PR=32,ink='var(--p-ink)',muted='var(--p-muted)',up='var(--p-up)',down='var(--p-down)',oi='var(--p-oi)',price='var(--p-price)',rv='var(--p-rvol)';
const n=v=>isNum(v)?String(v):'—';
const percent=v=>isNum(v)?fmtSigned(v,2,'%'):'—';
let pin=null,pinDay=null,activeObserver=null;
export function slotPixel(start,open,close,width,tf,left=PL,right=PR){return left+((start+tf/2-open)/Math.max(tf,close-open))*(width-left-right);}
export function lineSegments(points,xs,tf){
  const segments=[];let run=[],prev=null;
  points.forEach((p,i)=>{if(!p||(prev!=null&&xs[i]-prev!==tf)){if(run.length)segments.push(run);run=[];}if(p){run.push(p);prev=xs[i];}else prev=null;});
  if(run.length)segments.push(run);return segments;
}
export function precisionPulse(a,later,{ruler,keyRows,how}){
  activeObserver?.disconnect();
  const raw=RD(),selected=RA(),group=raw.groups.market[state.scope]||raw.groups.market.all;
  const tf=raw.scans[selected]?.tf||raw.tf, picks=winPicks(), picked=picks?new Set(picks):null;
  const ts=raw.scans.map((sc,t)=>t).filter(t=>t<=selected&&!raw.scans[t].eod&&raw.scans[t].tf===tf&&isNum(raw.xs[t]));
  const last=ts.at(-1),selectedData=gNow(mkt(),a);
  if(pinDay!==state.dayKey||pin!==selected){pin=null;pinDay=state.dayKey;}
  let hovered=null,frame=0,geometry=[],currentRight=undefined;
  const theme=store.get('theme',(cfg().theme||'dark').toLowerCase().startsWith('light')?'light':'dark')==='dark'?'dark':'light';
  const root=h('section',{class:'precision-pulse','data-theme':theme,'aria-label':'Market vital signs and OI by sector'});
  const twin=h('div',{class:'precision-twin'}),left=h('div',{class:'precision-left'}),right=h('div',{class:'precision-right'});
  const clock=h('small',{}),range=h('small',{}),hint=h('small',{}),pinButton=h('button',{type:'button',onclick:()=>{if(pin!=null)pin=null;else if(last!=null)pin=selected;refresh(null);}},'Pin');
  const head=h('div',{class:'precision-head'},h('span',{},'01 / VITAL SIGNS ',clock),h('span',{class:'precision-head-actions'},h('button',{type:'button',title:'Earlier scans',onclick:()=>hooks.openLog?.()},'Log'),pinButton));
  const sub=h('div',{class:'precision-sub'},range,hint);
  const body=h('div',{class:'precision-body'}),ribbon=h('div',{class:'precision-location','aria-label':'Structural levels'});
  const names=[['DIRECTION','A/D ratio'],['MOMENTUM','Breadth impulse'],['PARTICIPATION','Unusual OI'],['PRICE · OI · RVOL','']];
  const bands=names.map(([name,note])=>{
    const status=h('span',{class:'precision-status'}),plot=h('div',{class:'precision-plot',tabindex:0,role:'img','aria-label':name+' chart; click to select candle'}),legend=h('div',{class:'precision-legend'});
    body.append(h('div',{class:'precision-band'},h('div',{class:'precision-band-head'},h('span',{},name,' ',h('small',{text:note})),status),plot,legend));return{plot,legend,status};
  });
  const cross=h('div',{class:'precision-cross','aria-hidden':'true'});body.append(cross);
  left.append(head,sub,body);twin.append(left,right);root.append(twin,ribbon);
  if(picked)root.append(h('p',{class:'precision-window-note',text:'Snapshot: legends, sector matrix and build-up panels use the picked window. Curves are session context; hover previews one actual candle.'}));
  const read=t=>st(group,t),scan=t=>raw.scans[t]?.range||raw.scans[t]?.label||raw.scans[t]?.time||'—';
  const open=raw.open,close=raw.close,pts=ts.map(t=>({t,x:raw.xs[t],q:read(t)})),xs=pts.map(p=>p.x);
  const item=(label,value,col)=>h('span',{},col?h('i',{style:{display:'inline-block',width:'7px',height:'4px',background:col}}):null,label,' ',h('b',{text:value,style:{color:col||ink}}));
  function draw(){
    if(!root.isConnected)return;
    geometry=bands.map(({plot},k)=>{
      const w=plot.clientWidth,H=plot.clientHeight;if(w<=PL+PR||H<20)return null;
      const x=t=>slotPixel(raw.xs[t],open,close,w,tf),pitch=(w-PL-PR)*tf/Math.max(tf,close-open),top=7,bottom=H-(k===3?20:7),ht=Math.max(1,bottom-top);
      const svg=s('svg',{viewBox:'0 0 '+w+' '+H,'aria-hidden':'true'}),el=(tag,attrs)=>s(tag,attrs,svg);
      if(!pts.length){el('text',{x:w/2,y:H/2,'text-anchor':'middle',fill:muted,'font-size':10,text:'Intraday readings unavailable'});plot.replaceChildren(svg);return null;}
      const text=(xx,yy,txt,col=muted,anchor='end')=>el('text',{x:xx,y:yy+3,fill:col,'font-size':8.5,'font-family':'ui-monospace,monospace','text-anchor':anchor,text:txt});
      const grid=(y,label,zero=false)=>{el('line',{x1:PL,x2:w-PR,y1:y,y2:y,stroke:zero?'var(--p-zero)':'var(--p-grid)','stroke-dasharray':zero?'3 3':null});if(label!=null)text(PL-5,y,label);};
      const scale=(lo,hi)=>z=>bottom-(z-lo)/(hi-lo)*ht;
      const series=(field,y,col,width=1.6)=>{const pairs=pts.map(p=>{const z=field(p.q);return isNum(z)?[x(p.t),y(z)]:null;});for(const seg of lineSegments(pairs,xs,tf)){if(seg.length===1){el('circle',{cx:seg[0][0],cy:seg[0][1],r:1.5,fill:col});continue;}el('polyline',{points:seg.map(p=>p.join(',')).join(' '),fill:'none',stroke:col,'stroke-width':width,'stroke-linejoin':'round','stroke-linecap':'round'});}};
      const focus=[],bars=[];
      if(k===0){
        const y=scale(0,100),get=q=>q.n&&isNum(q.up)?100*q.up/q.n:null;[0,50,100].forEach(z=>grid(y(z),z+'%',z===50));
        const pairs=pts.map(p=>isNum(get(p.q))?[x(p.t),y(get(p.q))]:null);
        for(const seg of lineSegments(pairs,xs,tf)){
          if(seg.length===1)el('circle',{cx:seg[0][0],cy:seg[0][1],r:1.5,fill:seg[0][1]<=y(50)?up:down});
          for(let i=1;i<seg.length;i++){const [ax,ay]=seg[i-1],[bx,by]=seg[i],mid=y(50),ca=ay<=mid?up:down,cb=by<=mid?up:down;
            const line=(x1,y1,x2,y2,c)=>el('line',{x1,y1,x2,y2,stroke:c,'stroke-width':1.65,'stroke-linecap':'round'});
            if(ca===cb)line(ax,ay,bx,by,ca);else{const mx=ax+(bx-ax)*(mid-ay)/(by-ay);line(ax,ay,mx,mid,ca);line(mx,mid,bx,by,cb);}
          }
        }focus.push({get,y,col:q=>get(q)>=50?up:down});
      }else if(k===1||k===2){
        const fields=k===1?['i_up','i_down']:['add_new','red_new'];
        const max=Math.max(1,...pts.flatMap(p=>fields.map(key=>isNum(p.q[key])?p.q[key]:0))),step=max>100?25:5,hi=Math.max(2,Math.ceil(max*1.12/step)*step),y=scale(k===1?-hi:0,hi),base=y(0);
        if(k===1){grid(y(hi),hi);grid(base,'0',true);grid(y(-hi),-hi);}else{grid(y(hi),hi);grid(y(hi/2),fmt(hi/2,1));grid(base,'0',true);}
        pts.forEach(p=>{if(k===1&&!p.q.i_n)return;if(k===2&&!(raw.scans[p.t].candles>0))return;const b=s('g',{},svg);bars.push([p.t,b]);const W=pitch*(k===1?.62:.74);
          fields.forEach((key,j)=>{const z=p.q[key];if(!isNum(z)||z<=0)return;const target=y(k===1&&j===1?-z:z);s('rect',{x:k===1?x(p.t)-W/2:x(p.t)+(j===0?-W/2:0),y:Math.min(base,target),width:k===1?W:W/2,height:Math.abs(base-target),fill:j?down:up},b);});
        });
      }else{
        const max=Math.max(.25,...pts.flatMap(p=>[p.q.med,p.q.oi_med]).filter(isNum).map(Math.abs)),bound=Math.ceil(max*1.12*4)/4,y=scale(-bound,bound);
        const rvals=pts.map(p=>p.q.rvol_med).filter(isNum).map(v=>v/100),rlo=Math.max(0,Math.floor(Math.min(1,...rvals)*2)/2-.25),rhi=Math.ceil(Math.max(1,...rvals)*2)/2+.25,yr=scale(rlo,rhi);
        [-bound,0,bound].forEach(z=>grid(y(z),fmt(z,2)+'%',z===0));
        [rlo,(rlo+rhi)/2,rhi].forEach(z=>text(w-PR+3,yr(z),fmt(z,1)+'×',rv,'start'));
        el('line',{x1:PL,x2:w-PR,y1:yr(1),y2:yr(1),stroke:rv,'stroke-opacity':.25,'stroke-dasharray':'2 3'});
        const getRV=q=>isNum(q.rvol_med)?q.rvol_med/100:null;
        series(q=>q.med,y,price,1.65);series(getRV,yr,rv,1.75);series(q=>q.oi_med,y,oi,2);
        focus.push({get:q=>q.med,y,col:()=>price},{get:getRV,y:yr,col:()=>rv},{get:q=>q.oi_med,y,col:()=>oi});
        for(let t=Math.ceil(open/60)*60;t<close;t+=60){text(PL+(t-open)/(close-open)*(w-PL-PR),H-7,hhmm(t),muted,'middle');}
      }
      const markers=focus.map(f=>({...f,node:el('circle',{r:3.3,fill:'var(--p-surface)','stroke-width':1.7,visibility:'hidden'})}));
      plot.replaceChildren(svg);return{x,markers,bars};
    });mark(hovered??last);
  }
  function mark(t){
    const x=geometry[0]?.x;if(t==null||!x){cross.hidden=true;return;}cross.hidden=false;cross.classList.toggle('pinned',pin!=null&&hovered==null);cross.style.transform='translate3d('+x(t)+'px,0,0)';
    for(const g of geometry){if(!g)continue;for(const f of g.markers){const q=read(t),z=f.get(q);f.node.setAttribute('visibility',isNum(z)?'visible':'hidden');if(isNum(z)){f.node.setAttribute('cx',g.x(t));f.node.setAttribute('cy',f.y(z));f.node.setAttribute('stroke',f.col(q));}}for(const [i,b] of g.bars)b.style.opacity=hovered!=null&&i!==t?'.45':picked&&!picked.has(i)?'.28':'1';}
  }
  function structural(t,q){
    const rows=t==null?keyRows(a):[['PDH','ABOVE','pdh','pdh',up],['PDV','ABOVE','vwap','pdv',up],['PDL','BELOW','pdl','pdl',down],['RVOL','ABOVE '+cfg().rvol_active,'rvol','rvol',rv]].map(([ac,label,k,vf,hue])=>({ac,label,k:q[k+'_k'],n:q[k+'_n'],pk:read(t-1)[k+'_k'],pn:read(t-1)[k+'_n'],vf,hue,raw:true}));
    ribbon.replaceChildren(...rows.map(r=>{
      const color=r.raw?r.hue:r.ac==='RVOL'?rv:r.ac==='PDL'?down:up,share=isNum(r.k)&&r.n>0?r.k/r.n:null,prev=isNum(r.pk)&&r.pn>0?r.pk/r.pn:null,comparable=isNum(r.n)&&isNum(r.pn)&&r.pn>0&&Math.abs(r.n-r.pn)/r.pn<=.1,delta=comparable&&isNum(r.k)&&isNum(r.pk)?r.k-r.pk:null;
      const title=h('span',{},r.ac+' '+r.label,' ',h('small',{text:'· was '+n(r.pk)})),count=h('span',{},h('b',{text:n(r.k)}),' / '+n(r.n));
      const info=t==null&&r.k>0?h('button',{type:'button',onclick:()=>openVital(r.vf)},title,h('br',{}),count):h('div',{},title,h('br',{}),count);
      return h('div',{class:'precision-loc'},info,h('div',{class:'precision-track'},share!=null?h('i',{style:{width:100*share+'%',background:color}}):null,prev!=null?h('em',{style:{left:100*prev+'%'}}):null),h('span',{},share==null?'—':Math.round(100*share)+'%',' ',h('span',{class:'p-delta',text:isNum(delta)?fmtSigned(delta,0):'—'})));
    }));
  }
  function refresh(t){
    const q=t==null?selectedData:read(t),i=t??selected;
    clock.textContent=' · '+scan(i);range.textContent=hhmm(open)+' → '+(raw.scans[i]?.eod?'NSE close':hhmm(Math.min(close,(raw.xs[i]??open)+tf)));hint.textContent=t!=null?'Preview · click to select':pin!=null?'Pinned · click another candle':picked?'Snapshot · '+picked.size+' picked':'Crosshair sync · click to pin';pinButton.textContent=pin!=null?'Reset ×':'Pin';
    const status=t==null?vitals(a):null,vcfg=cfg().vitals||{},share=q.n?q.up/q.n:null,impulse=q.i_n?q.i_up/q.i_n:null;
    const dir=status?.find(r=>r.key==='dir')?.status??(share==null?'—':share>=vcfg.direction_up_share?'Up':share<=vcfg.direction_down_share?'Down':'Balanced');
    const mom=status?.find(r=>r.key==='mom')?.status??(impulse==null?'—':impulse>=vcfg.momentum_up_share?'Rising':impulse<=vcfg.momentum_down_share?'Falling':'Flat');
    let run=t==null?intervalStreak(mkt(),a):0;if(t!=null){let sign=0;for(let j=t;j>=0;j--){const z=read(j);if(!z.i_n||j<t&&raw.xs[j+1]-raw.xs[j]!==tf)break;const sg=Math.sign(z.i_up-z.i_down);if(!sg||sign&&sg!==sign)break;sign=sg;run+=sg;}}
    const net=isNum(q.add_new)&&isNum(q.red_new)?q.add_new-q.red_new:null;
    bands[0].status.textContent=dir;bands[0].status.style.color=dir==='Up'?up:dir==='Down'?down:muted;bands[1].status.textContent=mom;bands[1].status.style.color=mom==='Rising'?up:mom==='Falling'?down:muted;bands[2].status.textContent=net==null?'Unavailable':net>0?'Net added':net<0?'Net reduced':'Balanced';bands[2].status.style.color=net>0?up:net<0?down:muted;bands[3].status.textContent='% / × · independent RVOL';
    bands[0].legend.replaceChildren(item('UP',n(q.up),up),item('DOWN',n(q.down),down),item('A/D',fmt(q.ad,2)));
    bands[1].legend.replaceChildren(item('ROSE',q.i_n?n(q.i_up):'—',up),item('FELL',q.i_n?n(q.i_down):'—',down),item('',run?Math.abs(run)+(run>0?'▲':'▼')+' IN A ROW':'—',run>0?up:run<0?down:null));
    bands[2].legend.replaceChildren(item('ADDED',isNum(q.add_new)?'+'+q.add_new:'—',up),item('REDUCED',isNum(q.red_new)?'−'+q.red_new:'—',down),item('OI UP',n(q.oi_up)+'/'+n(q.oi_n)),item('NET',fmtSigned(net,0)));
    bands[3].legend.replaceChildren(item('OI',percent(q.oi_med),oi),item('RVOL',isNum(q.rvol_med)?fmt(q.rvol_med/100,2)+'×':'—',rv),item('PRICE',percent(q.med),price));
    bands[3].plot.title='Existing market median price and net OI % versus previous close; RVOL is relative volume against its same-time 20-session average. Independent RVOL scale; crossings are not trade signals.';
    mark(t??last);structural(t,q);
    if(currentRight!==t||!right.children.length){const scroll=right.firstChild?.shadowRoot?.querySelector('.ledger')?.scrollTop||0;right.replaceChildren(ruler(a,{preview:t,compact:true}));const ledger=right.firstChild?.shadowRoot?.querySelector('.ledger');if(ledger)ledger.scrollTop=scroll;currentRight=t;}
  }
  function nearest(e){if(!ts.length)return null;const rect=e.currentTarget.getBoundingClientRect(),pos=e.clientX-rect.left;return ts.reduce((best,t)=>Math.abs(slotPixel(raw.xs[t],open,close,rect.width,tf)-pos)<Math.abs(slotPixel(raw.xs[best],open,close,rect.width,tf)-pos)?t:best,ts[0]);}
  for(const {plot} of bands){
    plot.addEventListener('pointermove',e=>{const t=nearest(e);if(t===hovered)return;hovered=t;if(!frame)frame=requestAnimationFrame(()=>{frame=0;if(root.isConnected)refresh(hovered);});});
    plot.addEventListener('click',e=>{const t=nearest(e);if(t!=null){pin=t;pinDay=state.dayKey;hooks.setAsof(t);}});
    plot.addEventListener('keydown',e=>{if(!['ArrowLeft','ArrowRight','Escape'].includes(e.key))return;e.preventDefault();e.stopPropagation();if(e.key==='Escape'){pin=null;hovered=null;refresh(null);return;}const idx=ts.indexOf(hovered??last),t=ts[Math.max(0,Math.min(ts.length-1,idx+(e.key==='ArrowLeft'?-1:1)))];if(t!=null){pin=t;pinDay=state.dayKey;hooks.setAsof(t);}});
  }
  body.addEventListener('pointerleave',()=>{hovered=null;if(frame){cancelAnimationFrame(frame);frame=0;}if(root.isConnected)refresh(null);});
  refresh(null);
  later.push(()=>{draw();if(typeof ResizeObserver!=='undefined'){activeObserver=new ResizeObserver(()=>{if(root.isConnected)draw();});activeObserver.observe(body);}});
  return root;
}
