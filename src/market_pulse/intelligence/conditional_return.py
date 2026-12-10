"""Causal two-factor conditional-return research; no live consumers."""
import numpy as np

MODEL_VERSION = "conditional-return-0.1-research"
WINDOW = 90
MIN_OBS = 89
MAX_CONDITION = 10.0
STATUS = (
    "warmup", "no_identity", "identity_change", "insufficient_sample",
    "degenerate", "ill_conditioned", "available"
)


def compute(accepted, leadership):
    """Simple returns; fit strictly before t; factors at t are observed, not forecast."""
    r = np.asarray(accepted, dtype=float)
    e = np.asarray(leadership["interval_eligible"])
    current = np.asarray(leadership["eligible"])
    m = np.asarray(leadership["market"].benchmark, dtype=float)
    p = np.asarray(leadership["peer"].benchmark, dtype=float)
    identity = np.asarray(leadership["peer"].identity)
    mid = np.asarray(leadership["market"].identity)
    provenance = np.asarray(leadership["interval_provenance"])
    if (r.ndim != 2 or not all(r.shape) or
            any(a.shape != r.shape for a in (e, current, m, p, identity, mid)) or
            e.dtype.kind != "b" or current.dtype.kind != "b" or
            identity.dtype.kind != "U" or mid.dtype.kind != "U" or
            provenance.shape != (len(r),) or
            not np.isin(provenance, ("verified", "assumed", "unknown")).all()):
        raise ValueError("Invalid leadership axes or provenance")
    prior = np.zeros_like(current)
    prior[1:] = current[:-1]
    if (not np.array_equal(e, prior) or
            not np.array_equal(mid, np.where(e, "market:tracked-loo", "")) or
            np.any((identity != "") & ~e) or np.any(e[provenance == "unknown"])):
        raise ValueError("Invalid interval identity or eligibility")
    for a in (r, m, p):
        if np.any(~np.isnan(a) & (~np.isfinite(a) | (a <= -1))):
            raise ValueError("Invalid simple returns")
    if np.any(np.isfinite(m) & ~e) or np.any(np.isfinite(p) & (identity == "")):
        raise ValueError("Benchmark without eligible identity")

    y = np.where(e, r, np.nan)
    complete = np.isfinite(y) & np.isfinite(m) & np.isfinite(p)
    T, N = r.shape
    out = {k: np.full(r.shape, np.nan) for k in
           ("alpha", "beta_market", "beta_peer", "condition", "expected", "residual")}
    status = np.zeros(r.shape, dtype=np.uint8)
    nobs = np.zeros(r.shape, dtype=np.uint16)
    run = np.zeros(N, dtype=np.int32)
    eps = np.finfo(float).eps

    for t in range(T):
        known = identity[t] != ""
        same = identity[t] == identity[t-1] if t else np.zeros(N, dtype=bool)
        run = np.where(known, np.where(same, run + 1, 1), 0)
        if t < WINDOW:
            continue
        status[t] = np.where(known, 2, 1)
        stable = run >= WINDOW + 1
        s = slice(t - WINDOW, t)
        for i in np.flatnonzero(stable):
            ok = complete[s, i]
            n = int(ok.sum())
            nobs[t, i] = n
            status[t, i] = 3
            if n < MIN_OBS:
                continue
            x = np.column_stack((m[s, i][ok], p[s, i][ok]))
            z = y[s, i][ok]
            mu = x.mean(axis=0)
            xc = x - mu
            scale = np.sqrt(np.mean(xc ** 2, axis=0))
            status[t, i] = 4
            if np.any(~np.isfinite(scale) |
                      (scale <= eps * np.max(np.abs(x), axis=0))):
                continue
            design = np.column_stack((np.ones(n), xc / scale))
            try:
                c, _, rank, singular = np.linalg.lstsq(design, z, rcond=None)
            except np.linalg.LinAlgError:
                continue
            if rank != 3 or singular[-1] <= 0:
                continue
            cond = float(singular[0] / singular[-1])
            out["condition"][t, i] = cond
            if not np.isfinite(cond) or cond > MAX_CONDITION:
                status[t, i] = 5
                continue
            b = c[1:] / scale
            a = c[0] - mu @ b
            if not np.isfinite(a) or not np.isfinite(b).all():
                continue
            status[t, i] = 6
            out["alpha"][t, i] = a
            out["beta_market"][t, i], out["beta_peer"][t, i] = b
            if np.isfinite(m[t, i]) and np.isfinite(p[t, i]):
                prediction = a + b[0] * m[t, i] + b[1] * p[t, i]
                if np.isfinite(prediction):
                    out["expected"][t, i] = prediction
                    if np.isfinite(y[t, i]):
                        residual = y[t, i] - prediction
                        if np.isfinite(residual):
                            out["residual"][t, i] = residual

    return dict(out, model_version=MODEL_VERSION, fit_status=status,
                training_observations=nobs, peer_identity=identity.copy(),
                interval_provenance=provenance.copy(),
                selectable=current & np.isfinite(out["residual"]))
