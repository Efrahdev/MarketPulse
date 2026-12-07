"""Open Interest Control rules ported from the legacy Market Pulse calculation."""
import math

RULES = ("chunk_or_print", "chunk", "print")
DEFAULTS = {
    "rule": "chunk_or_print",   # which additions count (see above)
    "above_x": 1.0,             # an above-average addition: more than 1x the clean average
    "print_x": 2.0,             # a single big print: at least 2x
    "chunk_window": 6,          # a chunk: at least chunk_need above-average additions within chunk_window back-to-back
    "chunk_need": 4,            # 15-minute candles of one session
    "join_atr": 0.2,            # additions within this many ATRs of each other form one zone
    "max_zone_atr": 0.6,        # a zone wider than this is split at its widest gap
    "zone_pad_atr": 0.05,       # each zone's band reaches this far past its outermost additions
    "zones": 3,                 # pressure zones kept in the data
}
def settings(cfg: dict | None) -> dict:
    """DEFAULTS with the app config's "oic" block on top (keys starting with "_" are help text)."""
    own = {k: v for k, v in (((cfg or {}).get("oic")) or {}).items() if not str(k).startswith("_")}
    s = {**DEFAULTS, **own}
    if s["rule"] not in RULES:
        s["rule"] = DEFAULTS["rule"]
    return s


def _sign(x) -> int:
    return 0 if x is None or x == 0 else (1 if x > 0 else -1)

def _groups(pts: list, atr: float, s: dict) -> list[list]:
    """The counted additions lined up by price: neighbours within join_atr x ATR form one zone; a zone wider than
    max_zone_atr x ATR is split at its widest gap (again, until every part fits)."""
    if not pts or not atr:
        return []
    ps = sorted(pts, key=lambda q: q["p"])
    join, wide = s["join_atr"] * atr, s["max_zone_atr"] * atr
    runs, cur = [], [ps[0]]
    for q in ps[1:]:
        if q["p"] - cur[-1]["p"] <= join:
            cur.append(q)
        else:
            runs.append(cur)
            cur = [q]
    runs.append(cur)
    out = []

    def split(g):
        if len(g) < 2 or g[-1]["p"] - g[0]["p"] <= wide:
            out.append(g)
            return
        i = max(range(len(g) - 1), key=lambda n: (g[n + 1]["p"] - g[n]["p"], -n))
        split(g[:i + 1])
        split(g[i + 1:])
    for g in runs:
        split(g)
    return out

def _light(g: list, pad: float) -> dict:
    a = sum(q["a"] for q in g)
    return {"lo": g[0]["p"] - pad, "hi": g[-1]["p"] + pad, "ctr": sum(q["p"] * q["a"] for q in g) / a, "a": a}

def walk(seq: list, atr: float | None, s: dict | None = None) -> dict:
    """The developing OIC over a run of candles, oldest first.

    seq: one dict per candle: c close, pv the price it counts at (its own VWAP; the close when missing), a the OI it
    added in shares (None when it cannot be read; <= 0 when it cut OI), y the clean average addition in shares, pc the
    previous close, j the session and k the candle number in that session (1 = 09:15 to 09:30). An end-of-day point
    carries eod=True instead of y and counts whenever it added OI.
    Returns line (the OIC after each candle: the OI-weighted average price of every counted addition so far, None
    before the first), oic (the last), pts (each counted addition: i its candle, at the candle where it counted, p its
    price, a shares, src where the price came from, mv its own move, kind chunk | print | eod), zones (every zone at
    the end, heaviest first, without roles; data only) and added (the shares counted)."""
    s = {**DEFAULTS, **(s or {})}
    use_chunk = s["rule"] in ("chunk_or_print", "chunk")
    use_print = s["rule"] in ("chunk_or_print", "print")
    win, need = int(s["chunk_window"]), int(s["chunk_need"])
    pts, line = [], []
    L = None
    S = A = 0.0             # the running sums: price x shares, shares
    counted: set = set()
    in_chunk: set = set()
    above: dict = {}        # session -> [(candle number, candle)] of its above-average additions so far
    for i, x in enumerate(seq):
        c, a = x.get("c"), x.get("a")
        new = []
        if c is not None and a is not None and a > 0:
            if x.get("eod"):
                new.append(i)
            elif x.get("y") and x["y"] > 0:
                is_above, is_big = a > s["above_x"] * x["y"], a >= s["print_x"] * x["y"]
                if is_big and use_print:
                    new.append(i)
                if is_above and use_chunk and x.get("k") is not None:
                    run = above.setdefault(x.get("j"), [])
                    run.append((x["k"], i))
                    inside = [q for kk, q in run if kk > x["k"] - win]
                    if len(inside) >= need:
                        for q in inside:
                            in_chunk.add(q)
                            new.append(q)
        for q in sorted(set(new)):
            if q in counted:
                continue
            counted.add(q)
            xq = seq[q]
            p = xq.get("pv") if xq.get("pv") is not None else xq["c"]
            aq = float(xq["a"])
            S += p * aq
            A += aq
            pc = xq.get("pc")
            pts.append({"i": q, "at": i, "p": p, "a": aq, "src": xq.get("psrc") or ("vwap" if xq.get("pv") is not None else "close"),
                        "mv": _sign(xq["c"] - pc) if pc is not None else 0, "eod": bool(xq.get("eod")),
                        "d": xq.get("d"), "j": xq.get("j"), "k": xq.get("k")})
        if A > 0:
            L = S / A
        line.append(L)
    for p in pts:
        p["kind"] = "eod" if p["eod"] else "chunk" if p["i"] in in_chunk else "print"
    return {"line": line, "oic": L, "pts": pts, "zones": zones_of(pts, atr, s), "added": A}

def zones_of(pts: list, atr: float | None, s: dict | None = None, price: float | None = None) -> list[dict]:
    """Every zone of these counted additions, heaviest first: band (lo, hi), centre, shares (a), share of all the
    counted shares, rupees (value), how many candles, who built it (the share added on candles whose price rose,
    and fell), how much came in chunks, the days it was built on, and its role against `price` (support below it,
    resistance above it, inside when price is in the band)."""
    s = {**DEFAULTS, **(s or {})}
    tot = sum(q["a"] for q in pts)
    pad = s["zone_pad_atr"] * (atr or 0.0)
    out = []
    for g in _groups(pts, atr, s):
        z = _light(g, pad)
        a = z["a"]
        lng = sum(q["a"] for q in g if q["mv"] > 0) / a
        sht = sum(q["a"] for q in g if q["mv"] < 0) / a
        days: dict = {}
        for q in g:
            days[q.get("d")] = days.get(q.get("d"), 0.0) + q["a"]
        z.update({"share": a / tot if tot else None, "value": sum(q["p"] * q["a"] for q in g), "n": len(g),
                  "long": lng, "short": sht, "who": "longs" if lng >= 0.6 else "shorts" if sht >= 0.6 else "both",
                  "chunk": sum(q["a"] for q in g if q.get("kind") == "chunk") / a,
                  "days": [(d, days[d] / a) for d in sorted(days, key=lambda d: (d is None, d))],
                  "first": min((q.get("d") or "", q.get("k") or 0) for q in g),
                  "last": max((q.get("d") or "", q.get("k") or 0) for q in g)})
        z["role"] = None if price is None else "support" if price > z["hi"] else "resistance" if price < z["lo"] else "inside"
        out.append(z)
    out.sort(key=lambda z: (-z["a"], z["ctr"]))
    return out
