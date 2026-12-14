"""Read-only Phase 2E replay using the accepted daily report and frozen minutes.

No EOD reconstruction, no writes to either database, no persistent cache.
The report is retrospective research, not an as-traded backtest.
"""
import argparse
from collections import Counter
from dataclasses import asdict
from datetime import date, datetime, time, timedelta
from types import SimpleNamespace
import hashlib
import json
from pathlib import Path
import subprocess
from time import perf_counter
from unittest.mock import patch

import numpy as np
from market_pulse.intelligence import sector_intraday as I
from market_pulse.storage import research
from market_pulse.intelligence import sector_replay as daily

QUANT = Path(__file__).resolve().parents[1]
ROOT = QUANT.parents[1]
DAILY_FINGERPRINT = 'e753aa4feb0e9947f9ea54a74e918f7ccbb83eb6899f39bb728cc01132ec95ed'
DAILY_REPLAY = '4142b9dc47cfcd4ff4a95035d12bb41a2cfe1be68875f7ba8fe68b42c8eff530'
BASE_HEAD = 'a2a8ec3'
FILES = {'src/market_pulse/intelligence/sector_intraday.py',
         'tests/test_quant_sector_intraday.py',
         'scripts/quant_replay_sector_intraday.py',
         'docs/quant_phase2e.md', 'config/quant_intraday_calendar_2026.json'}


def git(*args, cwd=QUANT):
    return subprocess.check_output(['git', *args], cwd=cwd, text=True).strip()


def read_daily(path):
    saved=json.loads(path.read_text(encoding='utf-8'))
    ident=saved['identity']
    digest=hashlib.sha256(json.dumps(ident,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
    if ident['return_fingerprint']!=DAILY_FINGERPRINT or digest!=DAILY_REPLAY or saved['replay_fingerprint']!=digest:
        raise ValueError('Wrong or modified accepted daily identity')
    if ident['params']['benchmark_coverage']!=1.0:
        raise ValueError('Strict daily baseline required')
    days=tuple(date.fromisoformat(d) for d in ident['sessions'])
    symbols=tuple(ident['symbols']); sectors=tuple(ident['sector_ids'])
    e=np.asarray(ident['eligible']); m=np.asarray(ident['membership'])
    if len(days)!=229 or len(symbols)!=220 or len(sectors)!=18 or e.shape!=(229,220) or m.shape!=(229,18,220):
        raise ValueError('Unexpected accepted daily axes')
    return ident,days,symbols,sectors,e,m


def prefix_check(o,c,q,e,m,out,p):
    n=len(o); total=0
    # Fixed predeclared cuts include warm-up, midpoint and late rows.
    for stop in sorted({1,min(n,p.history+1),min(n,p.history+2),n//2,max(1,n-1),n}-{0}):
        for slots in (1,4,10,25):
            cut=I.compute(o[:stop],c[:stop,:slots],q[:stop,:slots],e[:stop],m[:stop],params=p)
            for name,value in cut.items():
                target=out[name][:stop,:slots]
                if value.dtype.kind=='U': np.testing.assert_array_equal(value,target)
                else: np.testing.assert_allclose(value,target,atol=1e-12,rtol=1e-10,equal_nan=True)
                total+=value.size
    return total


def scalar_check(o,c,q,e,m,out,p):
    """Independent scalar oracle, including incomplete coverage and calibration."""
    import math
    D,K,N=c.shape; G=m.shape[1]; checks=0
    def avg(v): return math.fsum(v)/len(v) if v else math.nan
    def ratio(a,b): return a/b if b else math.nan
    def check(name,ix,value):
        nonlocal checks
        actual=out[name][ix]
        if isinstance(value,str): ok=actual==value
        else: ok=math.isclose(float(actual),float(value),rel_tol=1e-9,abs_tol=1e-12) or (math.isnan(float(actual)) and math.isnan(float(value)))
        if not ok: raise AssertionError(f'{name} {ix}: actual={actual} expected={value}')
        checks+=1
    rs=np.full((D,K,G),np.nan); acc=np.full_like(rs,np.nan)
    for t in range(D):
        intended=[j for j in range(N) if t and e[t-1,j]]
        groups=[[j for j in intended if m[t-1,g,j]] for g in range(G)] if t else [[] for _ in range(G)]
        active={j for j in intended if math.isfinite(o[t,j]) and o[t,j]>0}
        for k in range(K):
            active={j for j in active if q[t,k,j] and math.isfinite(c[t,k,j]) and c[t,k,j]>0}
            rr={j:float(c[t,k,j]/o[t,j]-1) for j in active}
            rr={j:v for j,v in rr.items() if math.isfinite(v) and v>-1}
            def bench(ids,name,ix,minimum):
                vals=[rr[j] for j in ids if j in rr]; n=len(ids); v=len(vals); raw=avg(vals)
                result=raw if n==v and n>=minimum else math.nan
                for field,value in ((name+'_expected',n),(name+'_observed',v),(name+'_coverage',ratio(v,n)),('raw_'+name+'_return',raw),(name+'_return',result)):
                    check(field,ix,value)
                return result
            market=bench(intended,'market',(t,k),p.min_market)
            for g,ids in enumerate(groups):
                ix=(t,k,g); group=bench(ids,'group',ix,p.min_group)
                rel=math.log1p(group)-math.log1p(market) if math.isfinite(group) and math.isfinite(market) else math.nan
                rs[ix]=rel; check('relative_log',ix,rel)
                check('relative_return',ix,math.expm1(rel) if math.isfinite(rel) else math.nan)
                pos=sum(rr[j]>market for j in ids if j in rr) if math.isfinite(market) else math.nan
                check('breadth_positive',ix,pos)
                breadth=ratio(pos,len(ids)) if math.isfinite(group) and math.isfinite(market) else math.nan
                check('breadth',ix,breadth)
                a=p.acceleration_slots
                if k>=2*a-1:
                    oldest=0. if k==2*a-1 else rs[t,k-2*a,g]
                    acc[ix]=rel-2*rs[t,k-a,g]+oldest
                check('acceleration',ix,acc[ix])
                scores=[]
                for name,x in (('impulse',rs),('acceleration_scaled',acc)):
                    vals=[float(v) for v in x[max(0,t-p.history):t,k,g] if math.isfinite(v)]
                    count=len(vals) if t>=p.history else math.nan
                    mu=avg(vals) if len(vals)==p.history else math.nan
                    sd=math.sqrt(math.fsum((v-mu)**2 for v in vals)/(p.history-1)) if math.isfinite(mu) else math.nan
                    z=(x[ix]-mu)/sd if math.isfinite(sd) and sd>=p.scale_floor and math.isfinite(x[ix]) else math.nan
                    for suffix,value in (('',z),('_prior_mean',mu),('_prior_sd',sd),('_prior_count',count)): check(name+suffix,ix,value)
                    scores.append(z)
                s,a=scores
                state='unavailable'
                if math.isfinite(s) and math.isfinite(a):
                    if abs(s)<=p.strength_deadband or abs(a)<=p.acceleration_deadband: state='neutral'
                    elif s>0: state='leading' if a>0 else 'weakening'
                    else: state='emerging' if a>0 else 'lagging'
                check('anomaly_regime',ix,state)
                conf='unavailable'
                if state!='unavailable' and math.isfinite(breadth):
                    conf='not_applicable' if state=='neutral' else 'mixed'
                    if state in ('leading','emerging'):
                        if breadth>=p.breadth_high: conf='confirmed'
                        elif breadth<=p.breadth_low: conf='contradicted'
                    if state in ('weakening','lagging'):
                        if breadth<=p.breadth_low: conf='confirmed'
                        elif breadth>=p.breadth_high: conf='contradicted'
                check('anomaly_breadth_confirmation',ix,conf)
    return checks


def calendar_closes(days, raw):
    eras=sorted((date.fromisoformat(x['from']),time.fromisoformat(x['cash']))
                for x in json.loads(raw.decode('utf-8-sig'))['closing_times'])
    return {d:next(t for start,t in reversed(eras) if start<=d) for d in days}


def recover_buckets(buckets, days, symbols, raw, closes, cutoff):
    """Only repair missing scheduled buckets; reject inconsistent overlap."""
    _,_,q,_,a=I.from_buckets(days,symbols,buckets,as_of=cutoff,session_closes=closes)
    result=dict(buckets)
    for t,d in enumerate(days):
        for j,s in enumerate(symbols):
            ident='NSE:'+s
            candles=raw.get(ident, {})
            missing=np.flatnonzero(a[t]&~q[t,:,j])
            if not candles or not len(missing): continue
            def aggregate(k):
                start=I.slot_end(d,int(k))-timedelta(minutes=15)
                rows=[candles.get(start+timedelta(minutes=i)) for i in range(15)]
                if any(x is None for x in rows): return None
                return SimpleNamespace(slot=int(k),open=float(rows[0][1]),close=float(rows[-1][4]),
                    high=float(max(x[2] for x in rows)),low=float(min(x[3] for x in rows)),
                    minutes=15,historical=True)
            old=result.get((ident,d),[])
            def agrees(b):
                new=aggregate(b.slot)
                return new is not None and all(abs(getattr(new,k)-getattr(b,k))<=1e-6
                                               for k in ('open','high','low','close'))
            if any(not agrees(b) for b in old if 0<=b.slot<I.SLOTS and q[t,b.slot,j]):
                continue
            adds=[b for k in missing if (b:=aggregate(k)) is not None]
            if adds:
                slots={b.slot for b in adds}
                result[ident,d]=sorted([b for b in old if b.slot not in slots]+adds,key=lambda b:b.slot)
    return result


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--db',type=Path,default=None,help='a nightly backup or copy (default: the newest verified backup; never the live database)')
    ap.add_argument('--daily',type=Path,required=True)
    ap.add_argument('--output',type=Path,required=True)
    ap.add_argument('--recovered-report',type=Path)
    args=ap.parse_args()
    if Path.cwd().resolve()!=QUANT or QUANT.name!='quant' or QUANT.parent.name!='.worktrees':
        raise RuntimeError('Run in .worktrees/quant')
    if git('branch','--show-current')!='quant/phase-01-foundation':
        raise RuntimeError('Unexpected Quant branch')
    git('merge-base','--is-ancestor',BASE_HEAD,'HEAD')
    changed=git('status','--porcelain','--untracked-files=all').splitlines()
    if any(line[3:] not in FILES for line in changed): raise RuntimeError('Unrelated Quant changes')
    if not args.db.is_file() or not args.daily.is_file(): raise FileNotFoundError('Frozen DB or accepted daily report missing')
    if args.output.resolve().parent!=(ROOT/'.worktrees/recovery').resolve() or args.output.suffix.lower()!='.json' or args.output.exists():
        raise ValueError('Output must be a new JSON file in recovery')
    before=git('rev-parse','HEAD',cwd=ROOT)
    ident,days,symbols,sectors,e,m=read_daily(args.daily)
    import duckdb
    from market_pulse.web.market_view import read_buckets
    from market_pulse.connectors.kite import history
    original_regular=history.regular_day
    cutoff=I.slot_end(days[-1],24)
    ids=['NSE:'+s for s in symbols]
    start=perf_counter(); parts=[]
    stat_before=args.db.stat()
    calendar=(QUANT/'config/quant_intraday_calendar_2026.json').read_bytes()
    calendar_hash=hashlib.sha256(calendar).hexdigest()
    closes=calendar_closes(days,calendar)
    raw={}; provenance=None; reference=None
    if args.recovered_report:
        reference=json.loads(args.recovered_report.read_text(encoding='utf-8'))
        provenance=reference['calendar_recovery']
        raw_path=Path(provenance['raw_acquisition'])
        raw_bytes=raw_path.read_bytes()
        if (reference['daily_replay']!=DAILY_REPLAY or reference['input_fingerprint']!='69bbed892d8e34118414e01c52c74739d01e472fc5e00c1855ef263904c1aa96'
                or hashlib.sha256(raw_bytes).hexdigest()!=provenance['raw_acquisition_sha256']
                or calendar_hash!=provenance['calendar_sha256']):
            raise ValueError('Recovery evidence or calendar identity mismatch')
        audit=json.loads(raw_bytes)
        if (audit['source']!='kite_historical' or audit['daily_replay']!=DAILY_REPLAY
                or audit['calendar_sha256']!=calendar_hash
                or (audit['frozen_size'],audit['frozen_mtime_ns'])!=(stat_before.st_size,stat_before.st_mtime_ns)):
            raise ValueError('Recovery evidence does not match frozen inputs')
        for record in audit['records']:
            ident_id=record['instrument']; rows=record['minutes']
            if ident_id not in ids or ident_id in raw: raise ValueError('Invalid recovery instrument')
            if not rows: continue
            stamps=[datetime.fromisoformat(row[0]) for row in rows]
            parsed=history.parse_candles(rows,min(stamps),max(stamps)+timedelta(minutes=1),False)
            if len(parsed)!=len(rows): raise ValueError('Duplicate recovery minute')
            if any(d.date() not in closes or not time(9,15)<=d.time()<closes[d.date()] for d in parsed):
                raise ValueError('Recovery minute outside scheduled session')
            raw[ident_id]=parsed
    print('=== PHASE 2E FROZEN MINUTE REPLAY ===',flush=True)
    with research.connect(args.db) as conn, patch.object(history,'regular_day',lambda d:d==date(2026,2,1) or original_regular(d)):
        # Keep all daily rows, including absent minute days; bound query batches.
        bounds=conn.execute('SELECT min(bar_start), max(bar_start) FROM market.bars_1m WHERE instrument_id IN (SELECT unnest(?::VARCHAR[])) AND closed',[ids]).fetchone()
        print('Frozen cash minute bounds:',bounds,flush=True)
        for lo in range(0,len(days),20):
            chunk=days[lo:lo+20]
            b=read_buckets(conn,ids,datetime.combine(chunk[0],time(9,15),I.IST),I.slot_end(chunk[-1],24))
            if raw: b=recover_buckets(b,chunk,symbols,raw,closes,cutoff)
            parts.append(I.from_buckets(chunk,symbols,b,as_of=cutoff,session_closes=closes))
            print('Minute batch',chunk[0],chunk[-1],'complete buckets:',int(parts[-1][2].sum()),flush=True)
    o,c,q,h,available=(np.concatenate([x[i] for x in parts],axis=0) for i in range(5))
    # A day with no input stays in the calibration calendar.
    summary=dict(sessions=len(days),stocks=len(symbols),sectors=len(sectors),slots=I.SLOTS,
                 sessions_with_any_complete_bucket=int(q.any(axis=(1,2)).sum()),
                 complete_buckets=int(q.sum()),historical_buckets=int(h.sum()),
                 nonhistorical_complete_buckets=int((q&~h).sum()),
                 sessions_without_complete_buckets=[d.isoformat() for t,d in enumerate(days) if not q[t].any()],
                 complete_by_session=q.sum(axis=(1,2)),complete_by_slot=q.sum(axis=(0,2)))
    # Fingerprint the exact canonical input arrays, not the full database or
    # an unverified claim about historical data availability.
    digest=hashlib.sha256(DAILY_REPLAY.encode())
    for v in (o,c,q,h,available,e,m):
        canonical=np.asarray(v,dtype='<f8' if v.dtype.kind=='f' else np.uint8,order='C')
        if canonical.dtype.kind=='f':
            canonical=canonical.copy()
            canonical[np.isnan(canonical)]=np.nan
        digest.update(repr(canonical.shape).encode())
        digest.update(canonical.tobytes())
    input_fingerprint=digest.hexdigest()
    if reference is not None and input_fingerprint!=reference['input_fingerprint']:
        raise ValueError('Offline recovery does not reproduce accepted input fingerprint')
    print('Aligned input fingerprint:',input_fingerprint,flush=True)
    results={}
    for lookback in (20,60):
        p=I.Parameters(history=lookback)
        tick=perf_counter(); out=I.compute(o,c,q,e,m,params=p); elapsed=perf_counter()-tick
        print('=== VERIFY HISTORY',lookback,'===',flush=True)
        scalar=scalar_check(o,c,q,e,m,out,p)
        prefix=prefix_check(o,c,q,e,m,out,p)
        item=dict(params=asdict(p),kernel_seconds=elapsed,scalar_cells=scalar,prefix_cells=prefix,
                  available={k:int(np.isfinite(v).sum()) for k,v in out.items() if v.dtype.kind!='U'},
                  market_valid_by_slot=np.isfinite(out['market_return']).sum(axis=0),
                  impulse_valid_by_slot=np.isfinite(out['impulse']).sum(axis=(0,2)),
                  acceleration_valid_by_slot=np.isfinite(out['acceleration_scaled']).sum(axis=(0,2)),
                  regime_counts=dict(Counter(out['anomaly_regime'].flat)),
                  latest_slot_counts=np.isfinite(out['impulse'][-1]).sum(axis=1),
                  latest_regimes=out['anomaly_regime'][-1])
        print(json.dumps(daily._jsonable({k:v for k,v in item.items() if k!='latest_regimes'}),allow_nan=False),flush=True)
        results[str(lookback)]=dict(summary=item,output=out)
    stat_after=args.db.stat()
    after=git('rev-parse','HEAD',cwd=ROOT)
    if (stat_before.st_size,stat_before.st_mtime_ns)!=(stat_after.st_size,stat_after.st_mtime_ns) or before!=after:
        raise RuntimeError('Frozen database metadata or production HEAD changed during replay')
    payload=dict(model=I.MODEL_VERSION,daily_replay=DAILY_REPLAY,daily_return=DAILY_FINGERPRINT,
                 input_fingerprint=input_fingerprint,sessions=days,symbols=symbols,sectors=sectors,reference_provenance=ident['reference_provenance'],
                 as_of=cutoff,db=str(args.db),db_size=stat_after.st_size,db_mtime_ns=stat_after.st_mtime_ns,
                 complete=q.sum(axis=2),historical=h.sum(axis=2),clock_available=available,
                 coverage=summary,results=results,production_before=before,production_after=after,
                 calendar_sha256=calendar_hash,calendar_recovery=provenance,
                 source_context='retrospective_frozen_minutes_plus_authenticated_recovery_unverified_vintage' if raw else 'retrospective_frozen_minutes_unverified_vintage',
                 limitations=['Opening-to-clock excludes overnight gaps; no claim of close-to-close intraday equivalence.',
                              'Canonical bucket counts and aggregate OHLC checked; no independent minute-vintage proof.',
                              'Daily reference provenance inherited from accepted research report, not live as-traded membership.',
                              'No future slots, no missing-day compression, no stale carry-forward, no relaxed coverage.',
                              'Anomaly quadrant is not the completed daily regime or a trading recommendation.',
                              '20-session primary and 60-session sensitivity are research parameters, not optimised.'])
    with args.output.open('x',encoding='utf-8') as f: json.dump(daily._jsonable(payload),f,allow_nan=False,separators=(',',':'))
    print('=== COVERAGE SUMMARY ===',flush=True)
    print(json.dumps(daily._jsonable({k:v for k,v in summary.items() if k not in ('sessions_without_complete_buckets','complete_by_session')}),allow_nan=False),flush=True)
    observed_days=[d.isoformat() for t,d in enumerate(days) if q[t].any()]
    print('First and last minute-covered dates:', observed_days[0] if observed_days else None, observed_days[-1] if observed_days else None, flush=True)
    print('Production HEAD unchanged:',before,flush=True)
    print('Audit report:',args.output,flush=True)
    print('Total seconds:',round(perf_counter()-start,3),flush=True)
    print('PHASE 2E REPLAY COMPLETE; availability and research acceptance remain separate.',flush=True)


if __name__=='__main__':
    main()
