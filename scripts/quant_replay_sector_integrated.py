"""Phase 2F offline acceptance using the two already accepted JSON reports.

No database, network, Kite, or changes to either source engine. Run in the
isolated research worktree; outputs only a new recovery JSON. Input identity
fingerprints are inherited, not proof of report-output cryptographic integrity.
"""
import argparse
from collections import Counter
from dataclasses import asdict
from datetime import date, datetime, time
import hashlib
import json
import math
from pathlib import Path
import subprocess
from time import perf_counter

import numpy as np
from market_pulse.intelligence import sector_integrated as F, sector_regime as S, sector_intraday as I

QUANT = Path(__file__).resolve().parents[1]
ROOT = QUANT.parents[1]
BASE = 'a5b830c14eaf1d4e91bbe70d8535c60b14e2fc72'
DAILY_RETURN = 'e753aa4feb0e9947f9ea54a74e918f7ccbb83eb6899f39bb728cc01132ec95ed'
DAILY_REPLAY = '4142b9dc47cfcd4ff4a95035d12bb41a2cfe1be68875f7ba8fe68b42c8eff530'
INTRADAY_INPUT = '69bbed892d8e34118414e01c52c74739d01e472fc5e00c1855ef263904c1aa96'
FILES = {'src/market_pulse/intelligence/sector_integrated.py','tests/test_quant_sector_integrated.py',
         'scripts/quant_replay_sector_integrated.py','docs/quant_phase2f.md'}


def require(ok, message):
    if not ok: raise ValueError(message)


def load(path):
    raw = path.read_bytes()
    return json.loads(raw),hashlib.sha256(raw).hexdigest()


def numeric(x):
    return np.asarray(x,dtype=float)


def arrays(output, nums, labels):
    return {**{k:numeric(output[k]) for k in nums},**{k:np.asarray(output[k]) for k in labels}}


def read_reports(daily, intra, calendar_raw):
    identity = daily['identity']
    digest = hashlib.sha256(json.dumps(identity,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
    require(digest==daily['replay_fingerprint']==DAILY_REPLAY and identity['return_fingerprint']==DAILY_RETURN,'Daily identity mismatch')
    require(identity['sector_version']==S.MODEL_VERSION and intra['model']==I.MODEL_VERSION,'Sector engine version mismatch')
    require(intra['daily_replay']==DAILY_REPLAY and intra['daily_return']==DAILY_RETURN and intra['input_fingerprint']==INTRADAY_INPUT,'Intraday identity mismatch')
    require(hashlib.sha256(calendar_raw).hexdigest()==intra['calendar_sha256'],'Calendar fingerprint mismatch')
    for a,b in [('sessions','sessions'),('symbols','symbols'),('sector_ids','sectors'),('reference_provenance','reference_provenance')]:
        require(identity[a]==intra[b],f'Axis/provenance mismatch: {a}')
    days = tuple(date.fromisoformat(d) for d in identity['sessions']); sectors = tuple(identity['sector_ids'])
    require((len(days),len(identity['symbols']),len(sectors))==(229,220,18),'Unexpected accepted axes')
    dp = S.Parameters(**identity['params']); ip = I.Parameters(**intra['results']['20']['summary']['params'])
    require(dp.benchmark_coverage==1.0 and dp.min_group==3 and ip==I.Parameters(),
            'Strict accepted research parameters required')
    e,m = np.asarray(identity['eligible']),np.asarray(identity['membership'])
    require(e.shape==(229,220) and m.shape==(229,18,220) and e.dtype.kind==m.dtype.kind=='b' and not (m.sum(axis=1)>1).any(),'Invalid shared reference axes')
    prior_e=np.zeros_like(e); prior_e[1:]=e[:-1]
    prior_m=np.zeros_like(m); prior_m[1:]=m[:-1]
    expected_m=prior_e.sum(axis=1); expected_g=(prior_e[:,None,:]&prior_m).sum(axis=2)
    d_raw=daily['output']; i_raw=intra['results']['20']['output']
    # Independently derive intended counts from shared membership; count parity
    # is an additional check, not proof that equal-size different cohorts match.
    for name,expected in [('market_expected',expected_m),('group_expected',expected_g)]:
        np.testing.assert_array_equal(numeric(d_raw[name]),expected)
        np.testing.assert_array_equal(numeric(i_raw[name]),np.repeat(expected[:,None,...],25,axis=1))
    d=arrays(d_raw,F.DAILY_NUMERIC,F.DAILY_LABELS); i=arrays(i_raw,F.INTRADAY_NUMERIC,F.INTRADAY_LABELS)
    for name,count in [('strength_5',1488),('strength_20',1120),('strength_60',480),('acceleration_scaled',1136)]:
        require(np.isfinite(d[name]).sum()==count,f'Daily availability changed: {name}')
    require((d['regime']!='unavailable').sum()==1120,'Daily regime count changed')
    require(np.isfinite(numeric(d_raw['market_return'])).sum()==221,'Daily market coverage changed')
    for name,count in [('relative_log',26096),('group_return',26486),('acceleration',22784),('impulse',12640),('acceleration_scaled',10288)]:
        require(np.isfinite(i[name]).sum()==count,f'Intraday availability changed: {name}')
    require(dict(Counter(i['anomaly_regime'].flat))=={'neutral':6346,'emerging':1105,'weakening':1056,'leading':873,'lagging':908,'unavailable':229*25*18-10288},'Intraday regime counts changed')
    require(np.isfinite(numeric(i_raw['market_return'])).sum()==1631,'Intraday market coverage changed')
    require(np.isfinite(i['impulse'][-1,:24]).sum()==16*24 and not np.isfinite(i['impulse'][-1,24]).any(),'Latest session calibration changed')
    eras=sorted((date.fromisoformat(x['from']),time.fromisoformat(x['cash'])) for x in json.loads(calendar_raw.decode('utf-8-sig'))['closing_times'])
    closes={d:next(t for start,t in reversed(eras) if start<=d) for d in days}
    cutoff=datetime.fromisoformat(intra['as_of'])
    require(cutoff==I.slot_end(days[-1],24),'Unexpected accepted replay cutoff')
    clock=np.asarray(intra['clock_available'])
    require(clock.dtype.kind=='b' and clock.shape==(229,25),'Invalid accepted clock mask')
    require(int(np.asarray(intra['complete']).sum())==364538,'Recovered bucket count changed')
    # Upstream report may contain count diagnostics at unscheduled slots;
    # actual prices/impulse must never be available there.
    for name in ('relative_log','group_return','impulse','acceleration','acceleration_scaled','breadth'):
        require(not np.isfinite(i[name][~clock]).any(),f'Price evidence beyond schedule: {name}')
    kw=dict(daily_days=days,intraday_days=days,daily_sectors=sectors,intraday_sectors=sectors,
            reference_provenance=identity['reference_provenance'],session_closes=closes,as_of=cutoff,daily_params=dp,intraday_params=ip)
    return d,i,kw,clock


def scalar_check(d,i,kw,out):
    """Scalar oracle independent of integration's vectorised masks."""
    days=kw['intraday_days']; G=len(kw['daily_sectors']); K=i['impulse'].shape[1]
    dp,ip=kw['daily_params'],kw['intraday_params']; checks=0
    def eq(a,b):
        nonlocal checks
        if isinstance(a,(float,np.floating)):
            ok=(math.isnan(a) and math.isnan(b)) or a==b
        else: ok=a==b
        if not ok: raise AssertionError(f'Scalar mismatch {a!r} != {b!r}, check {checks}')
        checks+=1
    def direction(x,threshold=0):
        if not math.isfinite(x): return 'unavailable'
        if x>threshold: return 'positive'
        if x<-threshold: return 'negative'
        return 'neutral'
    for t,day in enumerate(days):
        eq(out['daily_source_index'][t],t-1)
        eq(out['reference_provenance'][t],kw['reference_provenance'][t-1] if t else 'unavailable')
        for g in range(G):
            for name,v in d.items():
                expected=v[t-1,g] if t else ('unavailable' if name in F.DAILY_LABELS else math.nan)
                eq(out['daily'][name][t,g],expected)
                eq(out['daily_available'][name][t,g],expected!='unavailable' if name in F.DAILY_LABELS else math.isfinite(expected))
            ds=direction(d['strength_20'][t-1,g],dp.strength_deadband) if t else 'unavailable'
            eq(out['joint']['structural_direction'][t,g],ds)
            for k in range(K):
                ix=(t,k,g)
                clock=I.slot_end(day,k)<=kw['as_of'] and I.slot_end(day,k).time()<=kw['session_closes'][day]
                eq(out['clock_available'][t,k],clock)
                for name,v in i.items():
                    expected=v[ix] if clock else ('unavailable' if name in F.INTRADAY_LABELS else math.nan)
                    eq(out['intraday'][name][ix],expected)
                    eq(out['intraday_available'][name][ix],expected!='unavailable' if name in F.INTRADAY_LABELS else math.isfinite(expected))
                def value(name): return float(i[name][ix]) if clock else math.nan
                rel,z,rawacc,az=direction(value('relative_log')),direction(value('impulse'),ip.strength_deadband),direction(value('acceleration')),direction(value('acceleration_scaled'),ip.acceleration_deadband)
                b=value('breadth')
                breadth='unavailable' if not math.isfinite(b) else ('positive' if b>=ip.breadth_high else ('negative' if b<=ip.breadth_low else 'mixed'))
                behaviour='unavailable'
                if 'unavailable' not in (rel,z,breadth):
                    behaviour='mixed'
                    if rel in ('positive','negative'):
                        if rel==z==breadth: behaviour=rel
                        elif (rel=='positive' and 'negative' in (z,breadth)) or (rel=='negative' and 'positive' in (z,breadth)): behaviour='divergent'
                state=emerging='unavailable'
                if behaviour!='unavailable' and ds!='unavailable' and t and d['regime'][t-1,g]!='unavailable':
                    emerging='none'; state=behaviour
                    if behaviour in ('positive','negative'):
                        if ds==behaviour: state='confirmation'
                        else:
                            state='emerging_'+behaviour if ds=='neutral' else 'contradiction'
                            emerging='upside' if behaviour=='positive' else 'downside'
                support='unavailable'
                if 'unavailable' not in (rawacc,az,behaviour):
                    support='not_applicable'
                    if behaviour in ('positive','negative'):
                        support='supporting' if rawacc==az==behaviour else ('opposing' if rawacc==az and rawacc in ('positive','negative') else 'mixed')
                expected=dict(relative_direction=rel,impulse_direction=z,breadth_direction=breadth,raw_acceleration_direction=rawacc,
                              acceleration_anomaly_direction=az,behaviour=behaviour,state=state,emerging=emerging,acceleration_support=support)
                for name,val in expected.items():
                    eq(out['joint'][name][ix],val); eq(out['joint_available'][name][ix],val!='unavailable')
            eq(out['joint_available']['structural_direction'][t,g],ds!='unavailable')
    return checks


def prefix_check(d,i,kw,out):
    D,K=i['impulse'].shape[:2]; total=0
    for n in sorted({1, min(20,D),min(60,D),D//2,D-1,D}-{0}):
        for k in sorted({1,min(4,K),min(12,K),min(24,K),K}):
            for short in (False,True):
                end=n-int(short); days=kw['intraday_days'][:n]
                cut=F.assemble({name:v[:end] for name,v in d.items()},{name:v[:n,:k] for name,v in i.items()},
                      **{**kw,'daily_days':kw['daily_days'][:end],'intraday_days':days,
                         'reference_provenance':kw['reference_provenance'][:end],
                         'as_of':min(kw['as_of'],I.slot_end(days[-1],k-1))})
                for section in ('daily','daily_available','intraday','intraday_available','joint','joint_available'):
                    for name,v in cut[section].items():
                        np.testing.assert_array_equal(v,out[section][name][:n] if v.ndim==2 else out[section][name][:n,:k]); total+=v.size
                for name in ('clock_available','daily_source_index','reference_provenance'):
                    v=cut[name]; np.testing.assert_array_equal(v,out[name][:n,:k] if v.ndim==2 else out[name][:n]); total+=v.size
    return total


def jsonable(v):
    if isinstance(v,np.ndarray): return jsonable(v.tolist())
    if isinstance(v,np.generic): return jsonable(v.item())
    if isinstance(v,float) and not math.isfinite(v): return None
    if isinstance(v,dict): return {k:jsonable(x) for k,x in v.items()}
    if isinstance(v,(list,tuple)): return [jsonable(x) for x in v]
    return v


def fingerprint(out):
    h=hashlib.sha256(F.MODEL_VERSION.encode())
    def visit(prefix,x):
        if isinstance(x,dict):
            for k,v in sorted(x.items()): visit(prefix+'/'+k,v)
        else:
            a=np.asarray(x)
            h.update(prefix.encode()); h.update(str(a.shape).encode())
            if a.dtype.kind=='U': h.update(json.dumps(a.tolist(),ensure_ascii=True,separators=(',',':')).encode())
            else:
                a=np.array(a,dtype='<f8' if a.dtype.kind=='f' else '<i8',order='C',copy=True)
                if a.dtype.kind=='f': a[np.isnan(a)]=np.nan
                h.update(a.tobytes())
    visit('',out)
    return h.hexdigest()


def git(*args,cwd=QUANT):
    return subprocess.check_output(['git',*args],cwd=cwd,text=True).strip()


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    for name in ('daily','intraday','output'): ap.add_argument('--'+name,type=Path,required=True)
    args=ap.parse_args()
    require(Path.cwd().resolve()==QUANT and QUANT.name=='quant' and QUANT.parent.name=='.worktrees','Run in isolated quant worktree')
    require(git('branch','--show-current')=='quant/phase-01-foundation' and git('rev-parse','HEAD')==BASE,'Unexpected research checkpoint')
    changed=git('status','--porcelain','--untracked-files=all').splitlines()
    require(all(line[3:] in FILES for line in changed),'Unrelated Quant changes')
    require(args.output.resolve().parent==(ROOT/'.worktrees/recovery').resolve() and args.output.suffix.lower()=='.json' and not args.output.exists(),'Output must be new recovery JSON')
    before=git('rev-parse','HEAD',cwd=ROOT)
    daily,dh=load(args.daily); intra,ih=load(args.intraday)
    d,i,kw,clock=read_reports(daily,intra,(QUANT/'config/quant_intraday_calendar_2026.json').read_bytes())
    print('Accepted engine identities, axes, membership counts, availability: PASSED',flush=True)
    tick=perf_counter(); out=F.assemble(d,i,**kw); elapsed=perf_counter()-tick
    np.testing.assert_array_equal(out['clock_available'],clock)
    print('Independent scalar verification...',flush=True); scalar=scalar_check(d,i,kw,out)
    print('Prefix verification...',flush=True); prefix=prefix_check(d,i,kw,out)
    digest=fingerprint(out); times=[]
    for _ in range(7):
        tick=perf_counter(); trial=F.assemble(d,i,**kw); times.append(perf_counter()-tick)
        require(fingerprint(trial)==digest,'Nondeterministic integrated output')
    after=git('rev-parse','HEAD',cwd=ROOT)
    require(before==after and git('rev-parse','HEAD')==BASE,'Production or research HEAD changed during replay')
    counts={name:dict(Counter(v.flat)) for name,v in out['joint'].items()}
    report=dict(model=F.MODEL_VERSION,base=BASE,daily_replay=DAILY_REPLAY,intraday_input=INTRADAY_INPUT,
                daily_report_sha256=dh,intraday_report_sha256=ih,output_fingerprint=digest,
                sessions=[x.isoformat() for x in kw['intraday_days']],sectors=kw['daily_sectors'],
                as_of=kw['as_of'].isoformat(),daily_params=asdict(kw['daily_params']),intraday_params=asdict(kw['intraday_params']),
                scalar_cells=scalar,prefix_cells=prefix,first_assembly_ms=elapsed*1000,assembly_ms_samples=[x*1000 for x in times],
                assembly_median_ms=float(np.median(times)*1000),assembly_max_ms=max(times)*1000,
                scheduled_checkpoints=int(clock.sum()),joint_counts=counts,
                available={section:{name:int(v.sum()) for name,v in out[section].items()} for section in ('daily_available','intraday_available','joint_available')},
                latest={section:{name:v[-1] for name,v in out[section].items()} for section in ('daily','intraday','joint','daily_available','intraday_available','joint_available')},
                latest_daily_source=kw['daily_days'][out['daily_source_index'][-1]].isoformat(),latest_reference_provenance=out['reference_provenance'][-1],
                production_before=before,production_after=after,
                limitations=list(daily['limitations'])+list(intra['limitations'])+[
                    'Report identities bind accepted inputs; original report output bytes were not pre-pinned. Actual file SHA256 recorded here.',
                    'Historical publication vintage and live prior-day availability not independently verified.',
                    'Offline integration only; no live latency, strategy efficacy, costs or profitability claims.',
                    'Daily regime uses prior session output, not a same-day closing value; acceleration is an independent qualifier.'])
    with args.output.open('x',encoding='utf-8') as f: json.dump(jsonable(report),f,allow_nan=False,separators=(',',':'))
    print(json.dumps(jsonable({k:v for k,v in report.items() if k not in ('latest','sessions','sectors','limitations','available','joint_counts')}),indent=2,allow_nan=False),flush=True)
    print('JOINT STATE COUNTS:',counts['state'],flush=True)
    print('INTRADAY BEHAVIOUR COUNTS:',counts['behaviour'],flush=True)
    print('REPORT:',args.output,flush=True)
    print('PHASE 2F OFFLINE REPLAY PASSED; final acceptance and local commit remain separate.',flush=True)


if __name__=='__main__': main()
