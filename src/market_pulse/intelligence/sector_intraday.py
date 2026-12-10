"""Phase 2E research-only open-to-clock sector impulse; no daily mutation.

Axes: regular analytical session, 15-minute slot, stock/sector. Membership
and eligibility at row d-1 are fixed for the entire session d. NaN is missing.
"""
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo
import numpy as np
from . import benchmarks as B, returns as R, rolling_statistics as W
from .sector_regime import classify, Parameters as DailyParameters

MODEL_VERSION = 'sector-intraday-0.2-research'
IST = ZoneInfo('Asia/Kolkata')
SLOTS = 25
MINUTES = 15


@dataclass(frozen=True, slots=True)
class Parameters:
    history: int = 20
    acceleration_slots: int = 2
    scale_floor: float = 1e-12
    min_group: int = 3
    min_market: int = 3
    strength_deadband: float = .5
    acceleration_deadband: float = .5
    breadth_low: float = .4
    breadth_high: float = .6

    def __post_init__(self):
        DailyParameters(history=self.history, scale_floor=self.scale_floor,
                        min_group=self.min_group, min_market=self.min_market,
                        strength_deadband=self.strength_deadband,
                        acceleration_deadband=self.acceleration_deadband,
                        breadth_low=self.breadth_low, breadth_high=self.breadth_high)
        if (isinstance(self.acceleration_slots, (bool, np.bool_)) or
                not isinstance(self.acceleration_slots, (int, np.integer)) or
                not 1 <= self.acceleration_slots <= SLOTS // 2):
            raise ValueError('Invalid acceleration interval')


def _dates(days):
    days = tuple(days)
    if any(type(d) is not date for d in days) or any(a >= b for a,b in zip(days, days[1:])):
        raise ValueError('Expected ordered unique regular session dates')
    return days


def slot_end(day, k):
    if not 0 <= k < SLOTS:
        raise ValueError('Invalid slot')
    return datetime.combine(day, time(9,15), IST) + timedelta(minutes=MINUTES*(k+1))


def from_buckets(days, symbols, buckets, *, as_of, session_closes=None):
    """Adapt canonical market_view.read_buckets output; full 15-minute bars only.

    Caller supplies authoritative regular dates, canonical deduplicated minute
    source, and aware decision cutoff. No stale last-price fallback. A missing
    or invalid bucket breaks the opening-to-clock path for that stock/day.
    Historical flag is provenance, not proof of point-in-time data vintage.
    """
    days = _dates(days)
    symbols = tuple(symbols)
    if len(set(symbols)) != len(symbols) or any(not isinstance(s,str) or not s for s in symbols):
        raise ValueError('Invalid symbol axis')
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError('Decision time must be timezone-aware')
    if any(d > as_of.astimezone(IST).date() for d in days):
        raise ValueError('Future session in input axis')
    shape = (len(days), SLOTS, len(symbols))
    close = np.full(shape, np.nan)
    opening = np.full((len(days), len(symbols)), np.nan)
    complete = np.zeros(shape, bool)
    historical = np.zeros(shape, bool)
    # Explicit calendar required by the historical replay. None preserves the
    # fixed 15:30 synthetic/legacy adapter contract.
    closes = {d: time(15,30) for d in days} if session_closes is None else session_closes
    if any(not isinstance(closes.get(d),time) or closes[d].tzinfo is not None
           or not time(9,15) < closes[d] <= time(15,30) for d in days):
        raise ValueError('Missing or invalid cash session close')
    available = np.array([[slot_end(d,k) <= as_of and slot_end(d,k).time() <= closes[d]
                           for k in range(SLOTS)] for d in days],bool).reshape(len(days),SLOTS)
    for t,d in enumerate(days):
        for j,s in enumerate(symbols):
            seen = set()
            for bar in buckets.get(('NSE:'+s,d), ()):
                k = bar.slot
                if not 0 <= k < SLOTS or not available[t,k]:
                    continue
                if k in seen:
                    raise ValueError(f'Duplicate canonical bucket: {s} {d} {k}')
                seen.add(k)
                try:
                    o,c,h,l = map(float,(bar.open,bar.close,bar.high,bar.low))
                except (ValueError, TypeError):
                    continue
                if bar.minutes != MINUTES or not all(np.isfinite([o,c,h,l])) or not 0 < l <= min(o,c) <= max(o,c) <= h:
                    continue
                complete[t,k,j] = True
                historical[t,k,j] = bool(bar.historical)
                close[t,k,j] = c
                if k == 0:
                    opening[t,j] = o
    return opening, close, complete, historical, available


def _ratio(n,d):
    n,d = np.broadcast_arrays(n,d)
    out = np.full(n.shape,np.nan)
    np.divide(n,d,out=out,where=d>0)
    return out


def _normalise(x,p):
    mean,sd = W.prior_stats(x,p.history,1,ddof=1)
    count = W.rolling(x,p.history,'count',exclude=1)
    z = np.full(x.shape,np.nan)
    np.divide(x-mean,sd,out=z,where=np.isfinite(sd)&(sd>=p.scale_floor))
    return np.where(np.isfinite(z),z,np.nan),mean,sd,count


def compute(opening,close,complete,eligible,matrix,*,params=None):
    """Equal-weight buy-and-hold growth since today's open; strict coverage.

    opening [D,N], close/complete [D,K,N], eligible [D,N] and current
    sector membership [D,G,N] (not pre-shifted). All historical dates,
    including dates with no candles, must be supplied. Cutoff masked by caller.
    Acceleration: difference of two consecutive non-overlapping 30-minute
    relative-log increments by default; earlier slots remain unavailable.
    """
    p = params or Parameters()
    o,c = np.asarray(opening,float),np.asarray(close,float)
    q,e,m = map(np.asarray,(complete,eligible,matrix))
    if c.ndim!=3 or not 1<=c.shape[1]<=SLOTS:
        raise ValueError('Expected [D,K,N] close array')
    D,K,N=c.shape
    if o.shape!=(D,N) or q.shape!=c.shape or e.shape!=(D,N) or m.ndim!=3 or (m.shape[0],m.shape[2])!=(D,N):
        raise ValueError('Misaligned input axes')
    if any(v.dtype.kind!='b' for v in (q,e,m)) or (m.sum(axis=1)>1).any():
        raise ValueError('Expected boolean masks and unique sector membership')
    prefix=np.logical_and.accumulate(q & np.isfinite(c) & (c>0),axis=1)
    ret=np.where(prefix,R.simple_returns(c,o[:,None,:]),np.nan)
    G=m.shape[1]
    out={}
    for name in ('market_expected','market_observed','market_coverage','raw_market_return','market_return'):
        out[name]=np.full((D,K),np.nan)
    for name in ('group_expected','group_observed','group_coverage','raw_group_return','group_return','breadth','breadth_positive'):
        out[name]=np.full((D,K,G),np.nan)
    for t in range(D):
        expected=np.broadcast_to(e[t-1] if t else np.zeros(N,bool),(K,N))
        matrix_t=m[t-1] if t else np.zeros((G,N),bool)
        observed=expected & R.valid_returns(ret[t])
        for name,mat,minimum in (('market',None,p.min_market),('group',matrix_t,p.min_group)):
            n=expected.sum(1) if mat is None else B.counts(expected,mat)
            v=observed.sum(1) if mat is None else B.counts(observed,mat)
            raw=B.equal_weight(ret[t],observed,mat)
            out[name+'_expected'][t]=n
            out[name+'_observed'][t]=v
            out[name+'_coverage'][t]=_ratio(v,n)
            out['raw_'+name+'_return'][t]=raw
            out[name+'_return'][t]=np.where((v==n)&(n>=minimum),raw,np.nan)
        market=out['market_return'][t]
        positive=B.counts(observed & (ret[t]>market[:,None]),matrix_t)
        out['breadth_positive'][t]=np.where(np.isfinite(market[:,None]),positive,np.nan)
        out['breadth'][t]=np.where(np.isfinite(out['group_return'][t])&np.isfinite(market[:,None]),_ratio(positive,out['group_observed'][t]),np.nan)
    rs=R.relative_log_returns(out['group_return'],out['market_return'][:,:,None])
    out['relative_log']=rs
    out['relative_return']=R.simple_from_log(rs)
    # Opening relative log is exactly zero for portfolios with valid current paths.
    # Any missing endpoint blocks the acceleration; no cross-session differences.
    k=p.acceleration_slots
    padded=np.concatenate((np.zeros((D,1,G)),rs),axis=1)
    acc=np.full(rs.shape,np.nan)
    if K>=2*k:
        acc[:,2*k-1:]=padded[:,2*k:]-2*padded[:,k:-k]+padded[:,:-2*k]
    out['acceleration']=acc
    for name,x in (('impulse',rs),('acceleration_scaled',acc)):
        z,mean,sd,count=_normalise(x,p)
        out[name]=z
        out[name+'_prior_mean']=mean
        out[name+'_prior_sd']=sd
        out[name+'_prior_count']=count
    out['anomaly_regime'],out['anomaly_breadth_confirmation']=classify(out['impulse'],out['acceleration_scaled'],out['breadth'],p)
    # This is a same-clock anomaly quadrant, NOT a completed daily regime.
    return out
