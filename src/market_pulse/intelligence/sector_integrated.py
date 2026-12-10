"""Phase 2F research-only integration of accepted sector engine outputs.

One common analytical session axis, no same-day daily row, no stale fallback.
Daily arrays are [D,G]; intraday/joint arrays are [D,K,G]. The daily regime
and same-clock anomaly quadrant are never merged into a scalar score.
"""
from datetime import date, time
import numpy as np
from . import sector_regime as S, sector_intraday as I

MODEL_VERSION = 'sector-integrated-0.1-research'
DAILY_NUMERIC = ('rs_5','rs_20','rs_60','strength_5','strength_20','strength_60',
                 'acceleration','acceleration_scaled','breadth_5','breadth_20',
                 'breadth_change_5','group_return','group_coverage')
DAILY_LABELS = ('regime','breadth_confirmation')
INTRADAY_NUMERIC = ('relative_log','relative_return','group_return','group_coverage',
                    'impulse','impulse_prior_mean','impulse_prior_sd','impulse_prior_count',
                    'acceleration','acceleration_scaled','acceleration_scaled_prior_mean',
                    'acceleration_scaled_prior_sd','acceleration_scaled_prior_count','breadth')
INTRADAY_LABELS = ('anomaly_regime','anomaly_breadth_confirmation')
REGIMES = ('unavailable','neutral','leading','emerging','weakening','lagging')
CONFIRMATIONS = ('unavailable','not_applicable','mixed','confirmed','contradicted')


def _ids(ids):
    ids = tuple(ids)
    if not ids or any(not isinstance(x,str) or not x for x in ids) or len(set(ids)) != len(ids):
        raise ValueError('Expected nonempty unique sector identifiers')
    return ids


def _read(out, name, shape, labels=False):
    a = np.asarray(out[name])
    if a.shape != shape:
        raise ValueError(f'Wrong shape for {name}: {a.shape}, expected {shape}')
    if labels:
        allowed = REGIMES if name.endswith('regime') else CONFIRMATIONS
        if not np.isin(a,allowed).all():
            raise ValueError(f'Invalid classification in {name}')
        return a.astype('U16')
    if a.dtype.kind not in 'fiu' or np.isinf(a).any():
        raise ValueError(f'Invalid numeric input in {name}')
    a = a.astype(float,copy=False)
    if 'breadth' in name and 'change' not in name and np.any((a<0)|(a>1)):
        raise ValueError(f'Invalid fraction in {name}')
    return a


def _direction(x, deadband=0.):
    result = np.full(x.shape,'unavailable',dtype='U16')
    result[np.isfinite(x)] = 'neutral'
    result[x>deadband] = 'positive'
    result[x<-deadband] = 'negative'
    return result


def assemble(daily, intraday, *, daily_days, intraday_days, daily_sectors,
             intraday_sectors, reference_provenance, session_closes, as_of,
             daily_params=None, intraday_params=None):
    """Align already computed engine results, never recalculate either kernel.

    `daily_days` is the common calendar or its exact prefix lacking only the
    current session. Only row d-1 is ever read for session d. Caller warrants
    the prior daily output was actually available; retrospective replay cannot
    prove historical publication vintage. Intraday inputs must be causal
    completed-candle engine outputs on the uncompressed session axis.
    Calendar/cutoff is independently applied here, including special closes.
    """
    dp, ip = daily_params or S.Parameters(), intraday_params or I.Parameters()
    dd, days = I._dates(daily_days), I._dates(intraday_days)
    sectors = _ids(daily_sectors)
    if sectors != _ids(intraday_sectors):
        raise ValueError('Sector axes differ; no implicit reordering')
    D,G = len(days),len(sectors)
    if not D or len(dd) not in (D-1,D) or dd != days[:len(dd)]:
        raise ValueError('Daily axis must be the exact shared calendar or its one-row-short prefix')
    if as_of.tzinfo is None or as_of.utcoffset() is None or days[-1]>as_of.astimezone(I.IST).date():
        raise ValueError('Aware cutoff required; future session axis forbidden')
    reference = tuple(reference_provenance)
    if len(reference)!=len(dd) or any(not isinstance(x,str) or not x for x in reference):
        raise ValueError('Reference provenance must align to daily rows')
    shape = np.asarray(intraday['impulse']).shape
    if len(shape)!=3 or shape[0]!=D or shape[2]!=G or not 1<=shape[1]<=I.SLOTS:
        raise ValueError('Invalid intraday axes')
    K = shape[1]
    if any(not isinstance(session_closes.get(d),time) or session_closes[d].tzinfo is not None
           or not time(9,15)<session_closes[d]<=time(15,30) for d in days):
        raise ValueError('Missing or invalid explicit cash close')
    clock = np.array([[I.slot_end(d,k)<=as_of and I.slot_end(d,k).time()<=session_closes[d]
                       for k in range(K)] for d in days],bool)
    day_fields, day_flags, intra_fields, intra_flags = {},{},{},{}
    for name in DAILY_NUMERIC+DAILY_LABELS:
        labels = name in DAILY_LABELS
        x = _read(daily,name,(len(dd),G),labels)
        y = np.full((D,G),'unavailable' if labels else np.nan,dtype='U16' if labels else float)
        y[1:] = x[:D-1]
        day_fields[name] = y
        day_flags[name] = y!='unavailable' if labels else np.isfinite(y)
    for name in INTRADAY_NUMERIC+INTRADAY_LABELS:
        labels = name in INTRADAY_LABELS
        x = _read(intraday,name,shape,labels)
        y = np.where(clock[:,:,None],x,'unavailable' if labels else np.nan)
        intra_fields[name] = y
        intra_flags[name] = y!='unavailable' if labels else np.isfinite(y)
    # Economic direction and historical anomaly are intentionally independent.
    strength = _direction(day_fields['strength_20'],dp.strength_deadband)
    relative = _direction(intra_fields['relative_log'])
    impulse = _direction(intra_fields['impulse'],ip.strength_deadband)
    raw_acc = _direction(intra_fields['acceleration'])
    anomaly_acc = _direction(intra_fields['acceleration_scaled'],ip.acceleration_deadband)
    b = intra_fields['breadth']
    breadth = np.full(shape,'unavailable',dtype='U16')
    breadth[np.isfinite(b)] = 'mixed'
    breadth[b>=ip.breadth_high] = 'positive'
    breadth[b<=ip.breadth_low] = 'negative'
    known = (relative!='unavailable')&(impulse!='unavailable')&(breadth!='unavailable')
    behaviour = np.full(shape,'unavailable',dtype='U16')
    behaviour[known] = 'mixed'
    for side,opposite in (('positive','negative'),('negative','positive')):
        behaviour[known&(relative==side)&(impulse==side)&(breadth==side)] = side
        behaviour[known&(relative==side)&((impulse==opposite)|(breadth==opposite))] = 'divergent'
    # A neutral daily quadrant may still have strong/weak structural strength
    # (its acceleration is inside its deadband). Do not erase that strength.
    structural = strength[:,None,:]
    ready = known & (structural!='unavailable') & day_flags['regime'][:,None,:]
    state = np.full(shape,'unavailable',dtype='U24')
    state[ready] = 'mixed'
    state[ready&(behaviour=='divergent')] = 'divergent'
    for side,opposite in (('positive','negative'),('negative','positive')):
        state[ready&(behaviour==side)&(structural==side)] = 'confirmation'
        state[ready&(behaviour==side)&(structural==opposite)] = 'contradiction'
        state[ready&(behaviour==side)&(structural=='neutral')] = 'emerging_'+side
    # An early counter-structural move is flagged separately, not a reversal.
    emerging = np.full(shape,'unavailable',dtype='U16')
    emerging[ready] = 'none'
    emerging[ready&(behaviour=='positive')&(structural!='positive')] = 'upside'
    emerging[ready&(behaviour=='negative')&(structural!='negative')] = 'downside'
    # Acceleration is an independent qualifier, not an extra vote or gate.
    acceleration_support = np.full(shape,'unavailable',dtype='U16')
    ak = (raw_acc!='unavailable')&(anomaly_acc!='unavailable')&(behaviour!='unavailable')
    acceleration_support[ak] = 'not_applicable'
    for side,opposite in (('positive','negative'),('negative','positive')):
        active = ak&(behaviour==side)
        acceleration_support[active] = 'mixed'
        acceleration_support[active&(raw_acc==side)&(anomaly_acc==side)] = 'supporting'
        acceleration_support[active&(raw_acc==opposite)&(anomaly_acc==opposite)] = 'opposing'
    joint = dict(structural_direction=strength,relative_direction=relative,
                 impulse_direction=impulse,breadth_direction=breadth,
                 raw_acceleration_direction=raw_acc,acceleration_anomaly_direction=anomaly_acc,
                 behaviour=behaviour,state=state,emerging=emerging,acceleration_support=acceleration_support)
    return dict(daily=day_fields,daily_available=day_flags,intraday=intra_fields,
                intraday_available=intra_flags,joint=joint,
                joint_available={k:v!='unavailable' for k,v in joint.items()},
                clock_available=clock,daily_source_index=np.arange(D)-1,
                reference_provenance=np.asarray(('unavailable',)+reference[:D-1],dtype=str))
