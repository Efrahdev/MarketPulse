"""Read-only Phase 2 historical research integration. No production consumers."""
from dataclasses import asdict, replace
from datetime import date, datetime, timezone
from collections import Counter
import argparse
import hashlib
import json
import math
from pathlib import Path
import time

import numpy as np
from . import sector_regime as S, quality, universe, temporal_groups
from .settings import model, fingerprint

VERSION = 'sector-replay-0.1'


def align(inputs, validated, settings=None):
    """Use current membership exactly once; no inferred adjustments in eligibility."""
    p, tl = inputs.panel, inputs.reference_timeline
    if tl is None or p.provisional or inputs.clock != 'daily':
        raise ValueError('Completed temporal daily inputs required')
    if tuple(p.sessions) != validated.sessions or tuple(p.symbols) != validated.symbols or tuple(p.symbols) != tl.symbols:
        raise ValueError('Return/reference axes differ')
    from datetime import time as dt_time, timedelta
    ist = timezone(timedelta(hours=5, minutes=30))
    if tuple(tl.decisions) != tuple(datetime.combine(d, dt_time(15,30), ist) for d in p.sessions):
        raise ValueError('Reference session-close axis differs')
    if tl.membership.shape != validated.analytical.shape or validated.official_session.shape != validated.analytical.shape:
        raise ValueError('Invalid aligned arrays')
    # Eligibility is the existing daily quality/liquidity rule, on official
    # individual-session returns. Return continuity gates interval performance
    # independently. No inferred adjustment exemptions are passed.
    qp = replace(p, ret=validated.official_session)
    anchor = getattr(validated, 'anchor_session', None)
    if anchor is None:
        valid, _, _ = quality.panel_checks(qp, (), tracked=tl.included)
    else:
        # In explicit action-aware research, portfolio eligibility depends on
        # structurally valid closes, not on the incoming return's magnitude.
        valid = np.asarray(anchor)
        if valid.shape != validated.analytical.shape or valid.dtype.kind != 'b':
            raise ValueError('Invalid structural anchor mask')

    eligible, reason, _ = universe.membership(qp, valid, settings, tracked=tl.membership)
    groups = temporal_groups.build(tl)['sector']
    return eligible, reason, groups


def prefix_check(r, e, m, output, params):
    """Every prefix, fixed aligned axes; does not verify source vintage or loader."""
    checked = 0
    for stop in range(1, len(r)+1):
        cut = S.compute(r[:stop], e[:stop], m[:stop], params=params)
        for key, arr in cut.items():
            expected = output[key][:stop]
            if arr.dtype.kind in 'USb':
                np.testing.assert_array_equal(arr, expected, err_msg=f'{key} prefix {stop}')
            else:
                np.testing.assert_allclose(arr, expected, rtol=1e-10, atol=1e-12, equal_nan=True, err_msg=f'{key} prefix {stop}')
            checked += arr.size
    return checked


def scalar_check(r, e, m, out, p):
    """Independent scalar benchmark/strength/acceleration/breadth oracle.

    Diagnostic only; never a second production calculation engine.
    """
    tmax, n = r.shape
    gmax = m.shape[1]
    checks = 0
    def eq(key, idx, expected):
        nonlocal checks
        np.testing.assert_allclose(out[key][idx], expected, rtol=1e-9, atol=1e-12, equal_nan=True, err_msg=f'{key} {idx}')
        checks += 1
    def avg(xs):
        return math.fsum(xs)/len(xs) if xs else math.nan
    def ratio(a,b):
        return a/b if b else math.nan
    def total(xs, h):
        return math.fsum(xs) if len(xs)==h and all(math.isfinite(x) for x in xs) else math.nan
    def sample_sd(xs):
        if len(xs)!=p.history or not all(math.isfinite(x) for x in xs): return math.nan
        mu=avg(xs)
        return math.sqrt(math.fsum((x-mu)**2 for x in xs)/(len(xs)-1))
    def scale(x, sd):
        return x/sd if math.isfinite(sd) and sd>=p.scale_floor else math.nan
    market=[]; group=[[] for _ in range(gmax)]; daily=[[] for _ in range(gmax)]
    stock=[[] for _ in range(n)]; accel=[[] for _ in range(gmax)]
    rs5=[[] for _ in range(gmax)]
    for t in range(tmax):
        intended=[i for i in range(n) if t and e[t-1,i]]
        observed=[i for i in intended if math.isfinite(r[t,i]) and r[t,i]>-1]
        def bench(ids, valid, minimum, prefix, idx):
            raw=avg([float(r[t,i]) for i in valid]); cov=ratio(len(valid),len(ids))
            gated=raw if len(valid)>=minimum and cov>=p.benchmark_coverage else math.nan
            eq(prefix+'_expected',idx,len(ids)); eq(prefix+'_observed',idx,len(valid)); eq(prefix+'_coverage',idx,cov)
            eq('raw_'+prefix+'_return',idx,raw); eq(prefix+'_return',idx,gated)
            return gated
        mk=bench(intended,observed,p.min_market,'market',t); market.append(mk)
        for i in range(n):
            stock[i].append(math.log1p(float(r[t,i]))-math.log1p(mk) if i in observed and math.isfinite(mk) else math.nan)
        for g in range(gmax):
            idx=(t,g)
            ids=[i for i in intended if m[t-1,g,i]] if t else []
            valid=[i for i in observed if m[t-1,g,i]] if t else []
            gr=bench(ids,valid,p.min_group,'group',idx); group[g].append(gr)
            d=math.log1p(gr)-math.log1p(mk) if math.isfinite(gr) and math.isfinite(mk) else math.nan
            daily[g].append(d); eq('daily_relative_log',idx,d)
            for h in (5,20,60):
                arr=daily[g]; rs=total(arr[max(0,t-h+1):t+1],h)
                prior=arr[max(0,t-h-p.history+1):max(0,t-h+1)]
                sd=sample_sd(prior)
                eq(f'rs_{h}',idx,rs); eq(f'prior_vol_{h}',idx,sd); eq(f'strength_{h}',idx,scale(rs,sd*math.sqrt(h)))
                if h==5: rs5[g].append(rs)
                if h in (5,20):
                    cohort=[i for i in range(n) if e[t,i] and m[t,g,i]]
                    scores=[total(stock[i][max(0,t-h+1):t+1],h) for i in cohort]
                    finite=[x for x in scores if math.isfinite(x)]
                    pos=sum(x>0 for x in finite); cov=ratio(len(finite),len(cohort))
                    br=ratio(pos,len(finite)) if len(finite)>=p.min_group and cov>=p.breadth_coverage else math.nan
                    for key,val in [('breadth',br),('breadth_expected',len(cohort)),('breadth_observed',len(finite)),('breadth_positive',pos),('breadth_coverage',cov)]: eq(f'{key}_{h}',idx,val)
            a=(rs5[g][-1]-rs5[g][-6])/5 if t>=5 else math.nan
            accel[g].append(a); eq('acceleration',idx,a)
            prior=accel[g][max(0,t-10-p.history+1):max(0,t-10+1)]
            sd=sample_sd(prior); eq('acceleration_prior_sd',idx,sd); eq('acceleration_scaled',idx,scale(a,sd))
            eq('acceleration_prior_mean',idx,avg(prior) if len(prior)==p.history and all(math.isfinite(x) for x in prior) else math.nan)
            intended_common=[i for i in range(n) if t>=5 and e[t,i] and e[t-5,i] and m[t,g,i] and m[t-5,g,i]]
            paired=[(total(stock[i][max(0,t-4):t+1],5),total(stock[i][max(0,t-9):max(0,t-4)],5)) for i in intended_common]
            paired=[(x,y) for x,y in paired if math.isfinite(x) and math.isfinite(y)]
            cov=ratio(len(paired),len(intended_common))
            change=ratio(sum(int(x>0)-int(y>0) for x,y in paired),len(paired)) if len(paired)>=p.min_group and cov>=p.breadth_coverage else math.nan
            eq('breadth_change_5',idx,change); eq('breadth_change_cohort_n',idx,len(paired)); eq('breadth_change_cohort_coverage',idx,cov)
            s=out['strength_20'][idx]; a=out['acceleration_scaled'][idx]; b=out['breadth_5'][idx]
            state='unavailable'
            if math.isfinite(s) and math.isfinite(a):
                state='neutral'
                if abs(s)>p.strength_deadband and abs(a)>p.acceleration_deadband:
                    state=('leading' if a>0 else 'weakening') if s>0 else ('emerging' if a>0 else 'lagging')
            confirm='unavailable'
            if state!='unavailable' and math.isfinite(b):
                if state=='neutral': confirm='not_applicable'
                elif b>=p.breadth_high: confirm='confirmed' if state in ('emerging','leading') else 'contradicted'
                elif b<=p.breadth_low: confirm='contradicted' if state in ('emerging','leading') else 'confirmed'
                else: confirm='mixed'
            if out['regime'][idx]!=state or out['breadth_confirmation'][idx]!=confirm: raise AssertionError(f'Classification {idx}')
            checks+=2
    return checks


def _jsonable(x):
    if isinstance(x,np.ndarray): return _jsonable(x.tolist())
    if isinstance(x,np.generic): return _jsonable(x.item())
    if isinstance(x,float) and not math.isfinite(x): return None
    if isinstance(x,(list,tuple)): return [_jsonable(v) for v in x]
    if isinstance(x,dict): return {str(k):_jsonable(v) for k,v in x.items()}
    if isinstance(x,(date,datetime)): return x.isoformat()
    return x


def report(inputs, validated, settings=None, params=None):
    settings = model() if settings is None else settings
    params = S.Parameters() if params is None else params
    e, reason, groups = align(inputs, validated, settings)
    tl=inputs.reference_timeline; r=validated.analytical; m=groups.matrix
    start=time.perf_counter(); out=S.compute(r,e,m,params=params); elapsed=time.perf_counter()-start
    scalar=scalar_check(r,e,m,out,params)
    prefix=prefix_check(r,e,m,out,params)
    expected=out['market_expected']; observed=out['market_observed']
    raw=np.isfinite(out['raw_market_return']); gated=np.isfinite(out['market_return'])
    identity=dict(return_fingerprint=validated.fingerprint, source_context=validated.source_context,
                  replay_version=VERSION, sector_version=S.MODEL_VERSION, return_version=validated.model_version,
                  settings_fingerprint=fingerprint(settings), params=asdict(params),
                  sessions=validated.sessions, symbols=validated.symbols, sector_ids=groups.ids,
                  reference_provenance=tl.provenance,
                  reference_observations=[None if o is None else {'at':o.observed_at,'sha256':o.content_sha256} for o in tl.observations],
                  eligible=e, membership=m)
    ident=_jsonable(identity)
    digest=hashlib.sha256(json.dumps(ident,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
    def longest(mask):
        run=best=0
        for ok in mask:
            run=run+1 if ok else 0
            best=max(run,best)
        return best
    prior=np.zeros_like(e); prior[1:]=e[:-1]
    rejected=prior & ~np.isfinite(r)
    rejected_reasons=dict(Counter(str(x) for x in validated.analytical_reason[rejected])) if hasattr(validated,'analytical_reason') else {}
    summary=dict(sessions=len(r),stocks=r.shape[1],sectors=len(groups.ids),
                 accepted_returns=int(np.isfinite(r).sum()), reference_rows=dict(Counter(tl.provenance)),
                 eligibility_reasons=dict(Counter(universe.REASONS[int(x)] for x in reason.flat)),
                 market_raw_sessions=int(raw.sum()), market_gated_sessions=int(gated.sum()),
                 market_raw_but_gated=int((raw & ~gated).sum()),
                 market_coverage_failures=int(((expected>0)&(observed<expected)).sum()),
                 market_no_intended_members=int((expected==0).sum()),
                 market_below_minimum_observed=int(((expected>0)&(observed<params.min_market)).sum()),
                 eligible_rejected_intervals=int(rejected.sum()),
                 eligible_rejection_reasons=rejected_reasons,
                 longest_gated_market_run=longest(gated),
                 longest_gated_group_run={name:longest(np.isfinite(out['group_return'][:,j])) for j,name in enumerate(groups.ids)},
                 longest_relative_run={name:longest(np.isfinite(out['daily_relative_log'][:,j])) for j,name in enumerate(groups.ids)},
                 availability={k:int(np.isfinite(v).sum()) for k,v in out.items() if v.dtype.kind in 'fiu'},
                 regimes=dict(Counter(out['regime'].flat)), confirmation=dict(Counter(out['breadth_confirmation'].flat)),
                 scalar_cells=scalar, prefix_cells=prefix, kernel_seconds=elapsed)
    return _jsonable(dict(summary=summary,identity=identity,replay_fingerprint=digest,
                          limitations=['Retrospective price vintage unverified; not a point-in-time backtest.',
                          'Assumed reference rows are not historical observations.',
                          ('Eligibility uses structural price anchors; incomplete retrospective corporate-action register.'
                           if getattr(validated,'anchor_session',None) is not None else
                           'Eligibility uses official session return quality without inferred adjustment exemptions.'),
                          'Prefix verification is on aligned input arrays, not the database loader.'],
                          sector_names=groups.names, eligibility_reason=reason, output=out))


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--db',type=Path,default=None,help='a nightly backup or copy (default: the newest verified backup; never the live database)')
    ap.add_argument('--through',required=True,type=date.fromisoformat)
    ap.add_argument('--output',required=True,type=Path)
    ap.add_argument('--assume-current-reference',action='store_true')
    ap.add_argument('--expected-fingerprint')
    ap.add_argument('--corporate-actions',type=Path,help='Explicit retrospective event register; not production')
    args=ap.parse_args()
    if not args.db.is_file(): raise FileNotFoundError(args.db)
    if args.output.exists(): raise FileExistsError(args.output)
    if args.db.resolve()==args.output.resolve(): raise ValueError('Output must not be database')
    import duckdb
    from . import compute, membership_history, validated_returns
    assumed=membership_history.runtime_observation(lambda: datetime.now(timezone.utc)) if args.assume_current_reference else None
    from market_pulse.storage import research
    with research.connect(args.db) as conn:
        inputs=compute.load_inputs(conn,args.through,reference_mode='temporal',assumed_reference=assumed)
        from .corporate_actions import Registry
        register=Registry.load(args.corporate_actions) if args.corporate_actions else None
        v=validated_returns.load_research(conn,inputs.panel,allow_unverified_history=True,corporate_actions=register)
        if args.expected_fingerprint and v.fingerprint!=args.expected_fingerprint:
            raise ValueError(f'Unexpected validated input fingerprint {v.fingerprint}; expected {args.expected_fingerprint}')
        result=report(inputs,v)
    with args.output.open('x',encoding='utf-8') as f:
        json.dump(result,f,indent=2,allow_nan=False)
    print(json.dumps(result['summary'],indent=2,allow_nan=False))
    print('SESSION | REFERENCE | EXPECTED | OBSERVED | MARKET USABLE | SECTORS WITH REGIME')
    o=result['output']; identity=result['identity']
    for t,day in enumerate(identity['sessions']):
        print(day,identity['reference_provenance'][t],int(o['market_expected'][t]),int(o['market_observed'][t]),o['market_return'][t] is not None,sum(x!='unavailable' for x in o['regime'][t]),sep=' | ')
    print('RETURN FINGERPRINT:',v.fingerprint)
    print('REPLAY FINGERPRINT:',result['replay_fingerprint'])
    print('REPORT:',args.output)

if __name__=='__main__': main()
