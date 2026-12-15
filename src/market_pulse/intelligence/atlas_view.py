"""Forward Atlas detached consumer: serves a map that was computed offline, read-only, and refuses anything else.

FIXTURE-ONLY PROOF (draft PR 29). Nothing in the app imports this module: the live /api/rotation/atlas route is
still served by engine.py -> atlas_publisher.Publisher -> atlas.Store (computed in-process). This module shows what
a consumer of an offline precompute (atlas_offline.py) must do, with the same GET / status / readiness semantics as
atlas.Store, so it can be validated on an immutable fixture before any operational trigger is even proposed.

What it reads: only files under its own view root (CURRENT, views/<id>-<sha12>/meta.json and body.json).
What it never does: compute, import the Atlas kernels, numpy, pandas or duckdb, read the warm-start archive or any
database, write anything, start a thread or a timer, or fall back to an older or computed map.

A view is served only when every check passes against the expected pins given by the caller (independent of the
view's own metadata): contract, producer, model version, source fingerprint, inputs digest, as-of target (and so the
last session) and evidence quality. The pointer, the metadata and the body must agree on all of them and on the
publication id, byte count and sha256, and the metadata's own pins must hash to its inputs digest. The publication
id is monotonic: once a higher id has been validated, a lower one is refused as superseded, never served.

Concurrency: the consumer's state (expected pins and their epoch, the highest validated publication, the cached view
and the dated last-good record) is one immutable tuple. All file reads and hashing happen outside the lock; the lock
only guards the final compare-and-commit, which refuses a result validated under older expected pins or below the
high-water mark. A cached view is served only if the whole state tuple is still the one it was read from, so a
newer publication accepted meanwhile (or an expect()) sends the reader back to the pointer. Every status handed out
is a fresh copy.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from pathlib import Path

POINTER = "CURRENT"
VIEW_DIR = "views"
VIEW_NAME = re.compile(r"^(\d{1,12})-([0-9a-f]{12})$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
MAX_BODY = 64 << 20          # a map body is a few MB; anything larger is refused unread
MAX_META = 1 << 20
EXPECTED_KEYS = ("contract", "producer", "model_version", "source_fingerprint", "inputs_digest", "target",
                 "evidence")
ATTEMPTS = 3                 # validations retried when the expected pins change underneath one


def canonical(obj) -> bytes:
    """The one canonical JSON encoding used for digests (also by atlas_offline)."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, default=str).encode()


class Refused(Exception):
    """A view that must not be served. `state` is the readiness state the page shows (waiting, stale, failed)."""

    def __init__(self, state: str, detail: str):
        super().__init__(detail)
        self.state, self.detail = state, detail


def _read(path: Path, what: str, limit: int) -> bytes:
    try:
        with open(path, "rb") as f:
            raw = f.read(limit + 1)
    except FileNotFoundError:
        raise Refused("failed", f"{what} is missing") from None
    except OSError as exc:
        raise Refused("failed", f"{what} could not be read ({type(exc).__name__})") from None
    if len(raw) > limit:
        raise Refused("failed", f"{what} is too large")
    return raw


def _parse(raw: bytes, what: str) -> dict:
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise Refused("failed", f"{what} is malformed") from None
    if not isinstance(value, dict):
        raise Refused("failed", f"{what} is malformed")
    return value


def _is_int(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_target(t) -> bool:
    return (isinstance(t, dict) and isinstance(t.get("as_of_session"), str) and bool(t["as_of_session"])
            and all(isinstance(k, str) for k in t))


def _same(*values) -> bool:
    """Equal and present: compared by canonical bytes, so nested dicts compare by content, never by identity."""
    if any(v is None for v in values):
        return False
    first = canonical(values[0])
    return all(canonical(v) == first for v in values[1:])


def _sig(st) -> tuple:
    return (st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino, st.st_dev)


class Consumer:
    """Read-only view of an offline-published Atlas map."""

    def __init__(self, root, expected: dict):
        self.root = Path(root)
        self._lock = threading.Lock()      # guards only the tuple swaps below; no file IO is done while held
        # (epoch, expected pins, (highest id, its sha256), cached entry, last-good record)
        self._state = (0, self._check_expected(expected), (0, None), None, None)

    # ---- expected pins (from the caller, never from the view) ------------------------------------------------
    @staticmethod
    def _check_expected(expected):
        if not isinstance(expected, dict) or any(not expected.get(k) for k in EXPECTED_KEYS):
            raise ValueError(f"expected pins need {', '.join(EXPECTED_KEYS)}")
        frozen = json.loads(canonical(expected))         # a private deep copy: the caller's dict can change freely
        if not _is_target(frozen["target"]) or not isinstance(frozen["evidence"], dict):
            raise ValueError("expected target needs as_of_session; expected evidence must be an object")
        return frozen

    def expect(self, expected: dict):
        """New expected pins (for example a newer as-of target). Starts a new epoch: the cached view is dropped and
        no validation that began under the old pins can be committed or served. The high-water mark is kept."""
        frozen = self._check_expected(expected)
        with self._lock:
            epoch, _, highest, _, last_good = self._state
            self._state = (epoch + 1, frozen, highest, None, last_good)

    # ---- validation (no lock held) ---------------------------------------------------------------------------
    def _pointer(self):
        try:
            raw = _read(self.root / POINTER, "The publication pointer", 4096)
        except Refused as r:
            if r.detail.endswith("is missing"):
                raise Refused("waiting", "No offline Atlas map is published yet.") from None
            raise
        return raw, _parse(raw, "The publication pointer")

    @staticmethod
    def _check_meta(meta):
        strings = ("contract", "producer", "model_version", "source_fingerprint", "published_at", "last_session")
        if (not _is_int(meta.get("publication_id")) or not _is_int(meta.get("bytes"))
                or any(not isinstance(meta.get(k), str) or not meta[k] for k in strings)
                or not isinstance(meta.get("inputs_digest"), str) or not HEX64.match(meta["inputs_digest"])
                or not isinstance(meta.get("sha256"), str) or not HEX64.match(meta["sha256"])
                or not _is_target(meta.get("target")) or not isinstance(meta.get("evidence"), dict)
                or not isinstance(meta.get("pins"), dict)):
            raise Refused("failed", "The view metadata is malformed or incomplete")
        if hashlib.sha256(canonical(meta["pins"])).hexdigest() != meta["inputs_digest"]:
            raise Refused("failed", "The view metadata's pins do not hash to its inputs digest")

    def _validate(self, raw_ptr: bytes, ptr: dict, exp: dict, highest: tuple):
        pid, name, sha, size = ptr.get("publication_id"), ptr.get("view"), ptr.get("sha256"), ptr.get("bytes")
        if not (_is_int(pid) and pid > 0 and isinstance(name, str) and isinstance(sha, str) and HEX64.match(sha)
                and _is_int(size) and size >= 0):
            raise Refused("failed", "The publication pointer is malformed")
        m = VIEW_NAME.match(name)
        if not m or int(m.group(1)) != pid or m.group(2) != sha[:12]:
            raise Refused("failed", "The publication pointer does not name its own view")
        top, top_sha = highest
        if pid < top:
            raise Refused("stale", f"Publication {pid} is superseded by publication {top}")
        if pid == top and sha != top_sha:
            raise Refused("failed", f"Publication {pid} was replaced in place; a publication never changes")
        if pid < int(exp.get("min_publication_id") or 0):
            raise Refused("stale", f"Publication {pid} is older than the expected publication")
        view = self.root / VIEW_DIR / name
        meta_raw = _read(view / "meta.json", "The view metadata", MAX_META)
        meta = _parse(meta_raw, "The view metadata")
        self._check_meta(meta)
        body_path = view / "body.json"
        try:
            st = os.stat(body_path)
        except FileNotFoundError:
            raise Refused("failed", "The view body is missing (an incomplete publication)") from None
        except OSError as exc:
            raise Refused("failed", f"The view body could not be read ({type(exc).__name__})") from None
        if st.st_size != size or meta["bytes"] != size:
            raise Refused("failed", "The view body is truncated or its byte count does not match")
        if size > MAX_BODY:
            raise Refused("failed", "The view body is too large")
        body = _read(body_path, "The view body", size)
        if len(body) != size:
            raise Refused("failed", "The view body is truncated or its byte count does not match")
        if hashlib.sha256(body).hexdigest() != sha or meta["sha256"] != sha:
            raise Refused("failed", "The view body does not match its digest")
        payload = _parse(body, "The view body")
        pub, model, source = (payload.get(k) if isinstance(payload.get(k), dict) else {}
                              for k in ("publication", "model", "source"))
        agree = [("publication id", pid, meta["publication_id"], pub.get("id")),
                 ("published_at", meta["published_at"], payload.get("published_at")),
                 ("producer", meta["producer"], pub.get("producer")),
                 ("model version", meta["model_version"], model.get("version"), pub.get("model_version")),
                 ("source fingerprint", meta["source_fingerprint"], source.get("fingerprint"),
                  pub.get("source_fingerprint")),
                 ("inputs digest", meta["inputs_digest"], pub.get("inputs_digest")),
                 ("as-of target", meta["target"], pub.get("target")),
                 ("last session", meta["last_session"], meta["target"]["as_of_session"], source.get("last")),
                 ("evidence", meta["evidence"], pub.get("evidence")),
                 ("contract", meta["contract"], payload.get("contract"), pub.get("contract"))]
        for what, *values in agree:
            if not _same(*values):
                raise Refused("failed", f"The view's {what} is not the same in pointer, metadata and body")
        checks = [("contract", "failed", "The view is for another contract"),
                  ("producer", "failed", "The view was made by another producer"),
                  ("model_version", "failed", "The view was made by another model version"),
                  ("source_fingerprint", "failed", "The view was made from another source"),
                  ("inputs_digest", "failed", "The view's pinned inputs are not the expected ones"),
                  ("evidence", "failed", "The view's evidence quality is not the expected one"),
                  ("target", "stale", "The view is for another as-of target")]
        for key, state, detail in checks:
            if not _same(meta[key], exp[key]):
                raise Refused(state, detail)
        if exp.get("sha256") and exp["sha256"] != sha:
            raise Refused("failed", "The view body is not the expected one")
        status = canonical({"state": "ready", "detail": f"Offline map, publication {pid}.", "publication_id": pid,
                            "producer": meta["producer"], "model_version": meta["model_version"],
                            "source_fingerprint": meta["source_fingerprint"], "published_at": meta["published_at"],
                            "bytes": size, "sha256": sha, "inputs_digest": meta["inputs_digest"],
                            "target": meta["target"], "last_session": meta["last_session"],
                            "evidence": meta["evidence"]})
        last_good = (meta["last_session"], meta["published_at"], pid)
        # The cache key: the exact pointer and metadata bytes plus the body's stat signature (the body is hashed
        # once; metadata and pointer are small and re-read every request, so warm and fresh readers agree).
        return {"ptr": raw_ptr, "meta": meta_raw, "name": name, "sig": _sig(st), "body": body, "status": status,
                "pid": pid, "sha": sha, "last_good": last_good}

    def _hit(self, entry, raw_ptr):
        if entry is None or entry["ptr"] != raw_ptr:
            return False
        view = self.root / VIEW_DIR / entry["name"]
        if _read(view / "meta.json", "The view metadata", MAX_META) != entry["meta"]:
            return False
        try:
            return _sig(os.stat(view / "body.json")) == entry["sig"]
        except OSError:
            return False

    def _current(self):
        """The validated entry to serve, or Refused. Reads the pointer and metadata each call; the body is re-read
        and re-hashed only when the pointer, the metadata or the body file changes."""
        for _ in range(ATTEMPTS):
            snap = self._state
            epoch, exp, highest, cached = snap[0], snap[1], snap[2], snap[3]
            try:
                raw, ptr = self._pointer()
                if self._hit(cached, raw):
                    # Serve the cached view only if nothing was committed and no expect() ran since the snapshot:
                    # any commit or expect() replaces the whole tuple, so identity covers the epoch, the cached
                    # entry and the high-water mark at once. Otherwise read the pointer again.
                    if self._state is snap:
                        return cached
                    continue
                entry = self._validate(raw, ptr, exp, highest)
            except Refused:
                if self._state[0] != epoch:              # judged under pins that are no longer expected: again
                    continue
                raise
            with self._lock:                             # compare and commit; no IO in here
                cur_epoch, cur_exp, (top, top_sha), _, last_good = self._state
                if cur_epoch != epoch:
                    continue                             # expect() ran meanwhile: validate against the new pins
                if entry["pid"] < top:
                    raise Refused("stale", f"Publication {entry['pid']} is superseded by publication {top}")
                if entry["pid"] == top and entry["sha"] != top_sha:
                    raise Refused("failed", f"Publication {top} was replaced in place; a publication never changes")
                cur_cached = self._state[3]
                if cur_cached is not None and all(cur_cached[k] == entry[k] for k in ("ptr", "meta", "sig", "sha")):
                    return cur_cached                    # the same view is already committed: keep the tuple
                self._state = (cur_epoch, cur_exp, (entry["pid"], entry["sha"]), entry, entry["last_good"])
            return entry
        raise Refused("failed", "The published view or the expected pins kept changing while it was read; nothing is served")

    # ---- the same semantics as atlas.Store ----------------------------------------------------------------
    @staticmethod
    def _last_good(rec):
        return None if rec is None else {"last_session": rec[0], "published_at": rec[1], "publication_id": rec[2]}

    def _reply(self):
        try:
            entry = self._current()
            return 200, entry["body"], json.loads(entry["status"])      # bytes are immutable; status is a copy
        except Refused as r:
            st = {"state": r.state, "detail": r.detail, "last_good": self._last_good(self._state[4])}
            return 503, {"error": "The Atlas map is not current.", "atlas": dict(st)}, st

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
        pr = st.get("progress") if st.get("state") != "ready" else None
        return {"state": st.get("state"), "model_version": st.get("model_version"),
                "source_fingerprint": st.get("source_fingerprint"), "published_at": st.get("published_at"),
                "publication_id": st.get("publication_id"), "bytes": st.get("bytes"), "sha256": st.get("sha256"),
                "producer": st.get("producer"), "last_session": st.get("last_session"),
                "detail": st.get("detail"), "retry": st.get("retry"),
                "progress": {k: pr.get(k) for k in ("phase", "at", "queued_at", "target_session")}
                if isinstance(pr, dict) else None,
                "last_good": {k: lg.get(k) for k in ("last_session", "published_at")} if lg else None}
