"""Forward Atlas detached consumer: serves a map that was computed offline, read-only, and refuses anything else.

FIXTURE-ONLY PROOF (draft PR 29). Nothing in the app imports this module: the live /api/rotation/atlas route is
still served by engine.py -> atlas_publisher.Publisher -> atlas.Store (computed in-process). This module shows what
a consumer of an offline precompute (atlas_offline.py) must do, with the same GET / status / readiness semantics as
atlas.Store, so it can be validated on an immutable fixture before any operational trigger is even proposed.

What it reads: only files under its own view root (CURRENT, views/<id>-<sha12>/meta.json and body.json).
What it never does: compute, import the Atlas kernels, numpy, pandas or duckdb, read the warm-start archive or any
database, write anything, start a thread or a timer, or fall back to an older or computed map.

A view is served only when every check passes against the expected pins given by the caller (independent of the
view's own metadata): contract, producer (model) version, source fingerprint, inputs digest and as-of target, plus
the pointer, the metadata and the body agreeing on publication id, byte count and sha256. The publication id is
monotonic: once a higher id has been validated, a lower one is refused as superseded, never served.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

POINTER = "CURRENT"
VIEW_DIR = "views"
VIEW_NAME = re.compile(r"^(\d{1,12})-([0-9a-f]{12})$")
MAX_BODY = 64 << 20          # a map body is a few MB; anything larger is refused unread
EXPECTED_KEYS = ("contract", "model_version", "source_fingerprint", "inputs_digest", "target")


class Refused(Exception):
    """A view that must not be served. `state` is the readiness state the page shows (waiting, stale, failed)."""

    def __init__(self, state: str, detail: str):
        super().__init__(detail)
        self.state, self.detail = state, detail


def _read_json(path: Path, what: str, limit: int = 1 << 20):
    try:
        with open(path, "rb") as f:
            raw = f.read(limit + 1)
    except FileNotFoundError:
        raise Refused("failed", f"{what} is missing") from None
    except OSError as exc:
        raise Refused("failed", f"{what} could not be read ({type(exc).__name__})") from None
    if len(raw) > limit:
        raise Refused("failed", f"{what} is too large")
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise Refused("failed", f"{what} is malformed") from None
    if not isinstance(value, dict):
        raise Refused("failed", f"{what} is malformed")
    return value


class Consumer:
    """Read-only view of an offline-published Atlas map. Every change is one assignment of an immutable tuple."""

    def __init__(self, root, expected: dict):
        self.root = Path(root)
        self._expected = self._check_expected(expected)
        self._highest = (0, None)          # (id, sha256) of the highest publication ever validated
        self._cache = None                 # (pointer bytes, body stat signature, view) of the last validated view
        self._last_good = None             # dated record of the highest validated view (never served once refused)

    # ---- expected pins (from the caller, never from the view) ------------------------------------------------
    @staticmethod
    def _check_expected(expected):
        if not isinstance(expected, dict) or any(not expected.get(k) for k in EXPECTED_KEYS):
            raise ValueError(f"expected pins need {', '.join(EXPECTED_KEYS)}")
        return dict(expected)

    def expect(self, expected: dict):
        """New expected pins (for example a newer as-of target): the cached view is checked again before use."""
        self._expected = self._check_expected(expected)
        self._cache = None

    # ---- validation ------------------------------------------------------------------------------------------
    def _pointer(self):
        path = self.root / POINTER
        try:
            with open(path, "rb") as f:
                raw = f.read(4097)
        except FileNotFoundError:
            raise Refused("waiting", "No offline Atlas map is published yet.") from None
        except OSError as exc:
            raise Refused("failed", f"The publication pointer could not be read ({type(exc).__name__})") from None
        if len(raw) > 4096:
            raise Refused("failed", "The publication pointer is too large")
        try:
            ptr = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise Refused("failed", "The publication pointer is malformed") from None
        if not isinstance(ptr, dict):
            raise Refused("failed", "The publication pointer is malformed")
        return raw, ptr

    def _validate(self, raw_ptr: bytes, ptr: dict):
        exp = self._expected
        pid, name, sha, size = ptr.get("publication_id"), ptr.get("view"), ptr.get("sha256"), ptr.get("bytes")
        if not (isinstance(pid, int) and not isinstance(pid, bool) and pid > 0 and isinstance(name, str)
                and isinstance(sha, str) and isinstance(size, int) and not isinstance(size, bool)):
            raise Refused("failed", "The publication pointer is malformed")
        m = VIEW_NAME.match(name)
        if not m or int(m.group(1)) != pid or m.group(2) != sha[:12]:
            raise Refused("failed", "The publication pointer does not name its own view")
        top, top_sha = self._highest
        if pid < top:
            raise Refused("stale", f"Publication {pid} is superseded by publication {top}")
        if pid == top and sha != top_sha:
            raise Refused("failed", f"Publication {pid} was replaced in place; a publication never changes")
        if pid < int(exp.get("min_publication_id") or 0):
            raise Refused("stale", f"Publication {pid} is older than the expected publication")
        view = self.root / VIEW_DIR / name
        meta = _read_json(view / "meta.json", "The view metadata")
        body_path = view / "body.json"
        try:
            st = os.stat(body_path)
        except FileNotFoundError:
            raise Refused("failed", "The view body is missing (an incomplete publication)") from None
        if st.st_size != size or meta.get("bytes") != size:
            raise Refused("failed", "The view body is truncated or its byte count does not match")
        if size > MAX_BODY:
            raise Refused("failed", "The view body is too large")
        with open(body_path, "rb") as f:
            body = f.read(size + 1)
        if len(body) != size:
            raise Refused("failed", "The view body is truncated or its byte count does not match")
        digest = hashlib.sha256(body).hexdigest()
        if digest != sha or meta.get("sha256") != sha:
            raise Refused("failed", "The view body does not match its digest")
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise Refused("failed", "The view body is malformed") from None
        if not isinstance(payload, dict):
            raise Refused("failed", "The view body is malformed")
        pub = payload.get("publication") if isinstance(payload.get("publication"), dict) else {}
        model = payload.get("model") if isinstance(payload.get("model"), dict) else {}
        source = payload.get("source") if isinstance(payload.get("source"), dict) else {}
        same = [("publication id", pid, meta.get("publication_id"), pub.get("id")),
                ("published_at", meta.get("published_at"), payload.get("published_at"), meta.get("published_at")),
                ("producer version", meta.get("model_version"), model.get("version"), pub.get("model_version")),
                ("source fingerprint", meta.get("source_fingerprint"), source.get("fingerprint"),
                 pub.get("source_fingerprint")),
                ("inputs digest", meta.get("inputs_digest"), pub.get("inputs_digest"), meta.get("inputs_digest")),
                ("as-of target", meta.get("target"), pub.get("target"), meta.get("target")),
                ("contract", meta.get("contract"), payload.get("contract"), pub.get("contract"))]
        for what, a, b, c in same:
            if a is None or not (a == b == c):
                raise Refused("failed", f"The view's {what} is not the same in pointer, metadata and body")
        checks = [("contract", "contract", "failed", "The view is for another contract"),
                  ("model_version", "model_version", "failed", "The view was made by another producer version"),
                  ("source_fingerprint", "source_fingerprint", "failed", "The view was made from another source"),
                  ("inputs_digest", "inputs_digest", "failed", "The view's pinned inputs are not the expected ones"),
                  ("target", "target", "stale", "The view is for another as-of target")]
        for mk, ek, state, detail in checks:
            if meta.get(mk) != exp[ek]:
                raise Refused(state, detail)
        if exp.get("sha256") and exp["sha256"] != sha:
            raise Refused("failed", "The view body is not the expected one")
        status = {"state": "ready", "detail": f"Offline map, publication {pid}.", "publication_id": pid,
                  "model_version": meta["model_version"], "source_fingerprint": meta["source_fingerprint"],
                  "published_at": meta["published_at"], "bytes": size, "sha256": sha,
                  "inputs_digest": meta["inputs_digest"], "target": meta["target"],
                  "last_session": meta.get("last_session"), "evidence": meta.get("evidence")}
        sig = (st.st_size, st.st_mtime_ns, st.st_ino)
        return (raw_ptr, sig, (body, status))

    def _current(self):
        """(body, status) of the view to serve, or Refused. Reads the pointer each call; the body is re-read and
        re-hashed only when the pointer or the body file changes."""
        raw, ptr = self._pointer()
        cache = self._cache
        if cache is not None and cache[0] == raw:
            name = ptr.get("view") if isinstance(ptr.get("view"), str) else ""
            try:
                st = os.stat(self.root / VIEW_DIR / name / "body.json")
                if (st.st_size, st.st_mtime_ns, st.st_ino) == cache[1]:
                    return cache[2]
            except OSError:
                pass
        entry = self._validate(raw, ptr)
        body, status = entry[2]
        if status["publication_id"] >= self._highest[0]:
            self._highest = (status["publication_id"], status["sha256"])
        self._last_good = {k: status[k] for k in ("last_session", "published_at", "publication_id")}
        self._cache = entry
        return entry[2]

    # ---- the same semantics as atlas.Store ----------------------------------------------------------------
    def _reply(self):
        try:
            body, status = self._current()
            return 200, body, status
        except Refused as r:
            self._cache = None
            st = {"state": r.state, "detail": r.detail, "last_good": self._last_good}
            return 503, {"error": "The Atlas map is not current.", "atlas": st}, st

    def serve(self):
        """(http status, body) as GET /api/rotation/atlas: 200 with the validated bytes, else 503 with the reason."""
        code, body, _ = self._reply()
        return code, body

    def effective_status(self):
        return self._reply()[2]

    def readiness(self):
        """atlas.Store.readiness keys, plus the publication identity, byte count and digest of the served body."""
        st = self.effective_status() or {}
        lg = st.get("last_good")
        return {"state": st.get("state"), "model_version": st.get("model_version"),
                "source_fingerprint": st.get("source_fingerprint"), "published_at": st.get("published_at"),
                "publication_id": st.get("publication_id"), "bytes": st.get("bytes"), "sha256": st.get("sha256"),
                "detail": st.get("detail"), "retry": st.get("retry"),
                "last_good": {k: lg.get(k) for k in ("last_session", "published_at")} if lg else None}
