"""Research-only causal residual resilience; no trading classification."""
import warnings
import numpy as np

MODEL_VERSION = 'conditional-resilience-0.1-research'
HISTORY = 60
STRESS_WINDOW = 90
TAIL = .20
MIN_STRESS = 10
WINDOWS = (20, 40)


def _stable(identity, start, t):
    return (identity[t] != '') & np.all(identity[start:t] == identity[t], axis=0)


def _numeric(x, shape):
    a = np.asarray(x, dtype=float)
    if a.shape != shape or np.isinf(a).any():
        raise ValueError('Invalid numerical axes or infinite data')
    return a


def daily(residual, market, peer, expected, identity, eligible):
    """Completed daily rows; prior-only calibration and three-valued stress."""
    r = np.asarray(residual, dtype=float)
    if r.ndim != 2 or not all(r.shape):
        raise ValueError('Expected nonempty [T,N] arrays')
    shape = r.shape
    r, m, p, e = (_numeric(a, shape) for a in (r, market, peer, expected))
    ids, eligible = np.asarray(identity), np.asarray(eligible)
    if ids.shape != shape or ids.dtype.kind != 'U' or eligible.shape != shape or eligible.dtype.kind != 'b':
        raise ValueError('Invalid identity or eligibility')
    if np.any(m <= -1) or np.any(p <= -1):
        raise ValueError('Invalid factor return')
    if np.any(np.isfinite(r) & (~np.isfinite(m) | ~np.isfinite(p) | ~np.isfinite(e) | (ids == ''))):
        raise ValueError('Residual without required inputs')
    out = {k: np.full(shape, np.nan) for k in ('scale','z','market_threshold','peer_threshold','stress_median','adjusted_z','conditional_percentile')}
    for k in ('calibration_n','market_n','peer_n','stress_n'):
        out[k] = np.zeros(shape, np.int16)
    for k in ('market_event','peer_event','event','expected_loss'):
        out[k] = np.full(shape, -1, np.int8)
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', RuntimeWarning)
        for t in range(len(r)):
            if t >= STRESS_WINDOW:
                s = t-STRESS_WINDOW
                stable = _stable(ids,s,t)
                for factor, name in ((m,'market'),(p,'peer')):
                    past = factor[s:t]
                    n = np.isfinite(past).sum(axis=0)
                    out[name+'_n'][t,stable] = n[stable]
                    ok = stable & (n >= STRESS_WINDOW-1)
                    q = np.nanquantile(past, TAIL, axis=0, method='linear')
                    out[name+'_threshold'][t,ok] = q[ok]
                    known = ok & np.isfinite(factor[t])
                    out[name+'_event'][t,known] = ((factor[t,known] < 0) & (factor[t,known] <= q[known]))
                a,b = out['market_event'][t],out['peer_event'][t]
                known = (a >= 0) & (b >= 0)
                out['event'][t,known] = (a[known] == 1) | (b[known] == 1)
                known = (out['event'][t] == 1) & np.isfinite(e[t])
                out['expected_loss'][t,known] = e[t,known] < 0
            if t < HISTORY:
                continue
            s = t-HISTORY
            stable = _stable(ids,s,t)
            past = r[s:t]
            n = np.isfinite(past).sum(axis=0)
            out['calibration_n'][t,stable] = n[stable]
            centre = np.nanmedian(past,axis=0)
            scale = 1.4826*np.nanmedian(np.abs(past-centre),axis=0)
            ref = np.max(np.where(np.isfinite(past),np.abs(past),0),axis=0)
            ok = stable & (n >= HISTORY-1) & np.isfinite(scale) & (scale > np.finfo(float).eps*ref)
            out['scale'][t,ok] = scale[ok]
            valid = ok & np.isfinite(r[t])
            out['z'][t,valid] = r[t,valid]/scale[valid]
            mask = (out['event'][s:t] == 1) & np.isfinite(past)
            n = mask.sum(axis=0)
            out['stress_n'][t,stable] = n[stable]
            good = valid & (out['event'][t] == 1) & (n >= MIN_STRESS)
            base = np.nanmedian(np.where(mask,past,np.nan),axis=0)
            out['stress_median'][t,good] = base[good]
            out['adjusted_z'][t,good] = (r[t,good]-base[good])/scale[good]
            lower = (mask & (past < r[t])).sum(axis=0)
            ties = (mask & (past == r[t])).sum(axis=0)
            out['conditional_percentile'][t,good] = 100*(lower[good]+.5*ties[good])/n[good]
    out['selectable'] = eligible & np.isfinite(out['z'])
    out['identity'] = ids.copy()
    if any(np.isinf(v).any() for v in out.values() if v.dtype.kind == 'f'):
        raise FloatingPointError('Nonfinite resilience calculation')
    return out


def persistence(residual, daily_out, window):
    """Window ending at completed t. Counts expose missingness; no inference of independence."""
    if window not in WINDOWS:
        raise ValueError('Unsupported persistence window')
    r = np.asarray(residual,dtype=float)
    ids, ev = daily_out['identity'],daily_out['event']
    z,u = daily_out['z'],daily_out['adjusted_z']
    out = {k:np.full(r.shape,-1,np.int16) for k in ('opportunities','unknown','observed','positive','z_observed','adjusted_observed','joint_positive','known_starts','complete_episodes','positive_episodes','expected_loss_observed')}
    out.update({k:np.full(r.shape,np.nan) for k in ('frequency','mean_residual','mean_z','joint_positive_frequency','mean_adjusted_z')})
    for t in range(window-1,len(r)):
        s=t-window+1
        w=slice(s,t+1)
        stable=_stable(ids,s,t)
        a=ev[w]; rr=r[w]; zz=z[w]; uu=u[w]
        stress=a==1
        valid=stress & np.isfinite(rr)
        vz=stress & np.isfinite(zz)
        vu=stress & np.isfinite(uu)
        n=stress.sum(axis=0); obs=valid.sum(axis=0); nz=vz.sum(axis=0); nu=vu.sum(axis=0)
        pos=(valid & (rr>0)).sum(axis=0); pu=(vu & (uu>0) & (rr>0)).sum(axis=0)
        unknown=(a<0).sum(axis=0)
        # A complete episode must have known nonstress boundaries, within the window
        # except the preceding boundary may be immediately before it. No missing residuals.
        starts=np.zeros(r.shape[1],int); completed=starts.copy(); positive=starts.copy()
        active=np.zeros(r.shape[1],bool); total=np.zeros(r.shape[1])
        prev=(ev[s-1]==0)&(ids[s-1]==ids[t]) if s else active.copy()
        for j in range(window):
            st=stress[j]; begin=st & prev
            starts+=begin
            finish=active & (a[j]==0)
            completed+=finish; positive+=finish & (total>0)
            total=np.where(begin,0.,total)
            active=(active | begin) & st & valid[j]
            total=np.where(active,total+np.where(valid[j],rr[j],0.),0.)
            prev=a[j]==0
        vals=dict(opportunities=n,unknown=unknown,observed=obs,positive=pos,z_observed=nz,adjusted_observed=nu,joint_positive=pu,known_starts=starts,complete_episodes=completed,positive_episodes=positive,expected_loss_observed=(valid & (daily_out['expected_loss'][w]==1)).sum(axis=0))
        for name,v in vals.items(): out[name][t,stable]=v[stable]
        raw=stable & (unknown==0) & (n>0) & (obs==n)
        scaled=raw & (nz==n)
        adjusted=raw & (nu==n)
        out['frequency'][t,raw]=pos[raw]/n[raw]
        out['mean_residual'][t,raw]=np.where(valid,rr,0).sum(axis=0)[raw]/n[raw]
        out['mean_z'][t,scaled]=np.where(vz,zz,0).sum(axis=0)[scaled]/n[scaled]
        out['joint_positive_frequency'][t,adjusted]=pu[adjusted]/n[adjusted]
        out['mean_adjusted_z'][t,adjusted]=np.where(vu,uu,0).sum(axis=0)[adjusted]/n[adjusted]
    if any(np.isinf(v).any() for v in out.values() if v.dtype.kind == 'f'):
        raise FloatingPointError('Nonfinite persistence calculation')
    return out


def compute(upstream, conditional):
    r=conditional['residual']
    d=daily(r,upstream['market'].benchmark,upstream['peer'].benchmark,conditional['expected'],upstream['peer'].identity,upstream['eligible'])
    return dict(model_version=MODEL_VERSION,daily=d,persistence={w:persistence(r,d,w) for w in WINDOWS})
