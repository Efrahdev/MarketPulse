"""Forward Atlas, latest-only release: the published map holds exactly the latest completed EOD freeze.

The canonical cells are still computed over the whole input window, so H40 and H20 get their genuine warm-up; only
the published payload is cut to the last session (atlas.build with freezes=1 and baseline=0). The values at that
freeze are the same as the last row of the ten-freeze map. Kernels, pinned gates and atlas.code_version() are
unchanged: this module is not part of the model hash and computes nothing of its own.

The browser reads a one-freeze map as latest-only: the stepper, replay, trails, drift, crossings and every reading
that needs an earlier freeze are shown as unavailable (atlas-model.js latestOnly).
"""
from __future__ import annotations

import time

from . import atlas

FREEZES = 1        # the latest completed session only
BASELINE = 0       # no earlier sessions are published


class TargetMismatch(ValueError):
    """The inputs or the map do not end on the session the build is for: never published."""


def check_inputs(m: atlas.MathInputs, session) -> None:
    """The finalised inputs must be non-empty and end exactly on the target session (no older or newer tail)."""
    sessions = tuple(m.sessions)
    if not sessions:
        raise TargetMismatch(f"The map inputs are empty; nothing is published for {session}")
    if str(sessions[-1]) != str(session):
        raise TargetMismatch(f"The map inputs end on {sessions[-1]}, not on the target session {session}; "
                             "nothing is published")


def prepare(m: atlas.MathInputs, *, effective=None, pause=None, current_key=None, session=None) -> atlas.Prepared:
    """atlas.prepare with the published payload cut to the latest freeze. Same key, skip rule and placeholder.

    session: the target session; when given, inputs that are empty or end on another session are refused before
    anything else, the identical-key skip included."""
    if session is not None:
        check_inputs(m, session)
    key = (atlas.code_version(), m.fingerprint)
    if current_key == key:
        return atlas.Prepared(key, None, {"skipped": True}, skip=True)
    t0 = time.perf_counter()
    cells = atlas.compute(m, pause)
    if pause is not None:
        pause()
    t1 = time.perf_counter()
    payload = atlas.build(m, cells, published_at=None, effective=effective, freezes=FREEZES, baseline=BASELINE,
                          pause=pause)
    atlas.check_not_empty(payload)
    if session is not None and payload["freezes"][-1]["session"] != str(session):
        raise TargetMismatch(f"The map's freeze is {payload['freezes'][-1]['session']}, not {session}")
    payload["published_at"] = atlas.PUBLISHED_AT
    body = atlas.encode(payload)
    if body.count(atlas._PLACEHOLDER) != 1:
        raise ValueError("The map body must hold the publication-time placeholder exactly once")
    t2 = time.perf_counter()
    meta = {"model_version": key[0], "source_fingerprint": key[1], "last_session": str(m.sessions[-1]),
            "freezes": len(payload["freezes"]), "compute_ms": round((t1 - t0) * 1000, 1),
            "encode_ms": round((t2 - t1) * 1000, 1), "bytes": len(body)}
    return atlas.Prepared(key, body, meta)
