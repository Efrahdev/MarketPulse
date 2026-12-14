"""Forward Atlas offline precompute into an immutable view: FIXTURE-ONLY engineering proof (draft PR 29).

Nothing in the app imports or schedules this module: no startup hook, timer, launcher, config switch or route.
The live map is still computed in-process (engine.py -> atlas_publisher.Publisher -> atlas.Store). This module is
run by hand through scripts/atlas_offline_proof.py on a synthetic panel or on an immutable fixture copy, never on
the operating database. Any operational trigger would be a separate change with its own approval.

What one publication does:
  1. Computes the map with the canonical code (atlas.prepare: the pinned gates and kernels, the same independent
     per-axis medians and gate states as the live map; nothing is re-implemented here).
  2. Binds the producer and contract version, the as-of target, the evidence quality and a digest of the full
     pinned inputs (calendar, universe, returns, membership and, for a warm-start fixture, the archive prefix rows,
     the normalised database tail, reference observations, the corporate-action register and the copy's bytes).
  3. Writes body.json and meta.json into a temporary folder, validates the final bytes, and renames the folder to
     views/<id>-<sha12> (immutable from then on).
  4. Checks that the target is still current and the pointer has not moved, then swaps CURRENT in one os.replace.
     The publication id is monotonic: one more than any id already used, including views left by a failed run.
A failure before the swap leaves CURRENT as it was, so a reader keeps the previous view or none. The same inputs,
producer and target as the current view publish nothing ("unchanged"), so equal clocks never make two different
publications from the same evidence. "Unchanged" is decided by validating the current view in full with the
detached consumer (pointer, metadata, bytes, digest, producer, model, source, inputs, target, evidence), never by
its metadata alone: a truncated, missing, malformed or foreign current view is replaced by a new, higher publication.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from . import atlas
from . import atlas_view
from .atlas_view import POINTER, VIEW_DIR, VIEW_NAME, canonical  # noqa: F401  (canonical: one shared encoding)

PRODUCER = "MarketPulse.atlas-offline/1"
LOCK = ".publish.lock"


class Failed(RuntimeError):
    """The publication did not happen; CURRENT is unchanged."""


class Superseded(Failed):
    """The target or the pointer changed while this publication was being made; nothing was swapped in."""


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def file_sha256(path: Path, text: bool = False) -> str:
    """sha256 of a file's bytes (text=True: line endings normalised, as code_version does)."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        if text:
            h.update(f.read().replace(b"\r\n", b"\n"))
        else:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- input pins
def math_pins(m: atlas.MathInputs) -> dict:
    """Digests of every array the canonical kernels read (not file times)."""
    r = np.array(m.returns, dtype="<f8")
    r[~np.isfinite(r)] = np.nan
    joined = lambda a: sha256_bytes("\x1f".join(str(v) for v in np.asarray(a, dtype=object).ravel()).encode())
    return {"math_fingerprint": m.fingerprint,
            "calendar": sha256_bytes(canonical([str(s) for s in m.sessions])),
            "universe": sha256_bytes(canonical([str(s) for s in m.symbols])
                                     + np.ascontiguousarray(m.eligible, dtype=np.uint8).tobytes()),
            "returns": sha256_bytes(np.ascontiguousarray(r).tobytes()),
            "membership": sha256_bytes(canonical([joined(m.sector), joined(m.industry),
                                                  sorted((str(k), str(v)) for k, v in m.sector_names.items())])),
            "provenance": sha256_bytes(canonical([str(p) for p in m.provenance]))}


def frame_digest(df) -> str:
    """Content digest of a pandas frame: column names, dtypes and row values in order (index ignored)."""
    import pandas as pd
    h = hashlib.sha256(canonical([[str(c), str(t)] for c, t in df.dtypes.items()]))
    h.update(np.ascontiguousarray(pd.util.hash_pandas_object(df, index=False).to_numpy()).tobytes())
    return h.hexdigest()


def warmstart_pins(tail, prefix, register: Path, database_copy: Path | None = None) -> dict:
    """Pins of the raw warm-start evidence: archive prefix, normalised tail, observations, register, copy bytes."""
    return {"prefix": {"manifest_sha256": prefix.manifest_sha256, "boundary": str(prefix.boundary),
                       "calendar": sha256_bytes(canonical(prefix.calendar)), "rows": frame_digest(prefix.rows),
                       "overlap": {str(d): frame_digest(f) for d, f in sorted(prefix.overlap.items())}},
            "tail": {"session": str(tail.session), "boundary": str(tail.boundary), "first": str(tail.first),
                     "calendar": sha256_bytes(canonical(tail.calendar)), "rows": frame_digest(tail.rows)},
            "reference_observations": (None if tail.observations is None
                                       else sha256_bytes(canonical(tail.observations))),
            "corporate_actions": file_sha256(register, text=True),
            "database_copy": file_sha256(database_copy) if database_copy is not None else None}


def inputs_digest(pins: dict) -> str:
    return sha256_bytes(canonical(pins))


def evidence_quality(m: atlas.MathInputs, report: dict | None) -> dict:
    """What the map's evidence is: always retrospective here; reconstructed when the warm-start prefix is used."""
    prov = {}
    for p in m.provenance:
        prov[str(p)] = prov.get(str(p), 0) + 1
    ws = None
    if report:
        ws = {k: report.get(k) for k in ("boundary", "prefix_sessions", "tail_sessions", "overlap_rows",
                                         "continuity_checked", "continuity_explained_by_register", "manifest_sha256")}
    return {"label": "retrospective; reference assumed where provenance says so; not dated observations"
                     if report else "retrospective",
            "reconstructed": bool(report), "provenance": prov, "warmstart": ws}


def target_of(m: atlas.MathInputs) -> dict:
    """The as-of target a consumer must expect: the last session and the calendar it closes."""
    return {"as_of_session": str(m.sessions[-1]), "first_session": str(m.sessions[0]), "sessions": len(m.sessions)}


# ---------------------------------------------------------------- the view folder
def _fsync_dir(path: Path):
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return                               # Windows cannot open a folder; the rename is still atomic there
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _write(path: Path, data: bytes):
    with open(path, "xb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def read_pointer(root: Path):
    try:
        ptr = json.loads((Path(root) / POINTER).read_bytes().decode("utf-8"))
        return ptr if isinstance(ptr, dict) else None
    except (OSError, ValueError, UnicodeDecodeError):
        return None


def _used_ids(root: Path) -> int:
    top = 0
    ptr = read_pointer(root)
    if ptr and isinstance(ptr.get("publication_id"), int):
        top = ptr["publication_id"]
    views = Path(root) / VIEW_DIR
    if views.is_dir():
        for p in views.iterdir():
            mm = VIEW_NAME.match(p.name)
            if mm:
                top = max(top, int(mm.group(1)))
    return top


def _cleanup(root: Path):
    """Remove leftovers of an interrupted publication (never a published view or CURRENT)."""
    for p in Path(root).glob(".tmp-*"):
        shutil.rmtree(p, ignore_errors=True)
    try:
        (Path(root) / (POINTER + ".tmp")).unlink()
    except FileNotFoundError:
        pass


def publish(m: atlas.MathInputs, *, root, pins: dict, evidence: dict, target: dict, current_target,
            clock=lambda: datetime.now(timezone.utc), effective=None, fault=None) -> dict:
    """Compute, validate and atomically publish one immutable view. Returns the outcome; raises Failed on any error
    (CURRENT unchanged). `current_target()` is asked just before the swap. `fault(step)` is a test hook."""
    root = Path(root)
    fault = fault or (lambda step: None)
    (root / VIEW_DIR).mkdir(parents=True, exist_ok=True)
    try:
        lock = os.open(root / LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        raise Failed(f"Another publication holds {LOCK}; remove it only if no publication is running") from None
    try:
        return _publish(m, root, pins, evidence, target, current_target, clock, effective, fault)
    except Failed:
        raise
    except Exception as exc:
        raise Failed(f"{type(exc).__name__}: {exc}") from exc
    finally:
        os.close(lock)
        try:
            os.unlink(root / LOCK)
        except OSError:
            pass


def _publish(m, root, pins, evidence, target, current_target, clock, effective, fault):
    _cleanup(root)
    # One normalised copy of the bound values: exactly what meta.json and the body will carry (and the digest of
    # the pins is the same as before normalising, because canonical() is idempotent).
    pins, evidence, target = (json.loads(canonical(v)) for v in (pins, evidence, target))
    digest = inputs_digest(pins)
    code = atlas.code_version()
    prev = read_pointer(root)
    previous = None
    if prev is not None or (root / POINTER).exists():
        # "Unchanged" only if the current view passes the detached consumer in full under this run's own pins.
        check = atlas_view.Consumer(root, {"contract": atlas.CONTRACT, "producer": PRODUCER, "model_version": code,
                                           "source_fingerprint": m.fingerprint, "inputs_digest": digest,
                                           "target": target, "evidence": evidence})
        status = check.effective_status()
        if status["state"] == "ready" and prev is not None and status["publication_id"] == prev.get("publication_id"):
            return {"outcome": "unchanged",
                    **{k: prev.get(k) for k in ("publication_id", "view", "sha256", "bytes")}}
        previous = {"state": status["state"], "detail": status["detail"]}

    prepared = atlas.prepare(m, effective=effective)            # the canonical kernels and gates
    pid = _used_ids(root) + 1
    at = clock()
    payload = json.loads(prepared.body_at(at))
    payload["publication"] = {"id": pid, "contract": payload["contract"], "producer": PRODUCER,
                              "model_version": prepared.meta["model_version"],
                              "source_fingerprint": prepared.meta["source_fingerprint"],
                              "inputs_digest": digest, "target": target, "evidence": evidence}
    body = atlas.encode(payload)
    sha = sha256_bytes(body)
    # Validate the final bytes, not the dict they came from.
    back = json.loads(body)
    if (back.get("contract") != atlas.CONTRACT or back["model"]["version"] != code
            or back["source"]["fingerprint"] != m.fingerprint or back["publication"]["id"] != pid
            or back["published_at"] != at.isoformat() or back["source"]["last"] != target["as_of_session"]):
        raise Failed("The final body does not carry its own identity")
    atlas.check_not_empty(back)
    meta = {"publication_id": pid, "contract": atlas.CONTRACT, "producer": PRODUCER, "model_version": code,
            "source_fingerprint": m.fingerprint, "inputs_digest": digest, "target": target,
            "published_at": at.isoformat(), "last_session": str(m.sessions[-1]), "bytes": len(body), "sha256": sha,
            "evidence": evidence, "pins": pins}
    name = f"{pid}-{sha[:12]}"
    tmp = root / f".tmp-{name}-{os.getpid()}"
    tmp.mkdir()
    fault("write_body")
    _write(tmp / "body.json", body)
    fault("write_meta")
    _write(tmp / "meta.json", canonical(meta))
    _fsync_dir(tmp)
    fault("rename_view")
    os.rename(tmp, root / VIEW_DIR / name)
    _fsync_dir(root / VIEW_DIR)
    fault("check_target")
    if current_target() != target:
        raise Superseded("The as-of target changed during the publication; the view was not swapped in")
    if read_pointer(root) != prev:
        raise Superseded("The pointer moved during the publication; the view was not swapped in")
    ptr = {"publication_id": pid, "view": name, "sha256": sha, "bytes": len(body)}
    fault("write_pointer")
    _write(root / (POINTER + ".tmp"), canonical(ptr))
    fault("replace_pointer")
    os.replace(root / (POINTER + ".tmp"), root / POINTER)
    _fsync_dir(root)
    return {"outcome": "published", **ptr, "published_at": at.isoformat(), "target": target,
            "inputs_digest": digest, "model_version": code, "source_fingerprint": m.fingerprint,
            "previous": previous}
