"""Forward Atlas routes served from a validated offline view, behind a default-off control (draft PR 29, unreleased).

What this replaces on this branch: the in-process Atlas producer. The engine no longer computes, schedules or
warm-starts an Atlas map (no atlas_publisher, no atlas.prepare, no warm-start archive or database read for Atlas).
/api/rotation/atlas, /api/rotation/atlas/status and the "atlas" part of /api/version are answered here, from the
offline view that atlas_offline.py published and atlas_view.Consumer validates. There is no fallback of any kind:
when anything is off, missing or wrong, the routes refuse (503) with the reason.

Three separate inputs, none derived from another:
  1. The control, config/atlas_view.local.json (git-ignored, local only). Absent, unreadable, malformed or anything
     but {"enabled": true, "view_root": <absolute>, "pin": <absolute>} means OFF. Written only by
     scripts/atlas_view_control.py (enable / disable / status). Default: absent, so off.
  2. The view root: the immutable views and CURRENT pointer an offline publication left (atlas_offline.py).
  3. The trusted daily pin: a small JSON file written by the engineering verifier (scripts/atlas_offline_proof.py
     verify --pin-out) from inputs it recomputed itself. It names the contract, producer, model version, source
     fingerprint, inputs digest, as-of target, evidence (receipt) quality, the exact publication id and sha256, and
     the daily data it is for: the session, the Rotation daily source fingerprint and model version (recomputed by
     the verifier from the same immutable copy), plus the daily generation and gate receipt it was written against.
     The expected truth comes only from this pin, never from the view's own metadata, CURRENT or file times.

Binding to the daily data (the engine passes only the identity it already has: session, generation, the daily
snapshot's input fingerprint and model version):
  - daily_gate(identity, expose) runs on the engine thread when a daily publication is about to be exposed. Under
    the lock it withdraws the current admission (the prior view is unavailable from that instant), draws a fresh
    random gate receipt, and only then calls expose(). A newer or a changed same-day daily therefore never sits
    beside the prior view.
  - A pin is admitted only if its daily part equals the current gate exactly: session, generation, receipt, daily
    source fingerprint and model version. A pin written for an earlier gate (a copied or rewritten old pin) names an
    old receipt; a pin for an older or rebuilt source names another fingerprint. Both are refused, whatever their
    file times. The receipt is anti-replay only, not truth: it is shown in the status for the verifier's operator.
  - There is no operational verifier: only engineering fixtures write pins, so on live data the map stays refused.
  - Admission happens only in refresh(), on the engine thread after its step (outside the step lock). Every read
    (GET, status, /api/version) also stats the control and the pin: a pin that changed or vanished since it was
    admitted withdraws the map at once, before any refresh.

Request cost: /api/version and the status route read memory plus two stats (control, pin). GET re-checks the view
through the consumer: the pointer and metadata (small) and a stat of the body; the body is read and hashed once per
publication change, outside every lock. Before a GET returns or commits, the control, the pin and the admission are
checked again, so a read that a disable, repoint, pin change or daily gate overtook is refused. Nothing here writes,
opens a database, starts a thread or a timer, or polls.
"""
from __future__ import annotations

import json
import os
import secrets
import threading
from datetime import datetime, timedelta, timezone
from itertools import count
from pathlib import Path

from .atlas_view import EXPECTED_KEYS, Consumer, canonical

HERE = Path(__file__).resolve()
CONTROL = HERE.parents[3] / "config" / "atlas_view.local.json"
PIN_KIND = "MarketPulse.atlas-daily-pin/1"
MAX_PIN = 64 << 10
MAX_CONTROL = 16 << 10
FUTURE_SKEW = timedelta(minutes=2)
# The daily identity a pin must match exactly. The engine supplies all but the receipt; the gate draws the receipt.
DAILY_KEYS = ("session", "daily_generation", "receipt", "source_fingerprint", "model_version")
_tokens = count(1)


def read_control(path: Path):
    """(enabled, view_root, pin) from the control file; anything unexpected is (False, None, None)."""
    try:
        with open(path, "rb") as f:
            raw = f.read(MAX_CONTROL + 1)
        cfg = json.loads(raw.decode("utf-8")) if len(raw) <= MAX_CONTROL else None
    except (OSError, ValueError, UnicodeDecodeError):
        return False, None, None
    if not isinstance(cfg, dict) or cfg.get("enabled") is not True:
        return False, None, None
    root, pin = cfg.get("view_root"), cfg.get("pin")
    if not (isinstance(root, str) and isinstance(pin, str) and os.path.isabs(root) and os.path.isabs(pin)):
        return False, None, None
    return True, root, pin


def check_pin(pin) -> dict:
    """The pin's schema: every expected key, the exact publication id, and the engineering label. Raises ValueError."""
    if not isinstance(pin, dict) or pin.get("kind") != PIN_KIND:
        raise ValueError("The pin is not a MarketPulse Atlas daily pin")
    missing = [k for k in EXPECTED_KEYS + ("publication_id", "label") if not pin.get(k)]
    if missing:
        raise ValueError(f"The pin lacks {', '.join(missing)}")
    pid = pin["publication_id"]
    if not (isinstance(pid, int) and not isinstance(pid, bool) and pid > 0):
        raise ValueError("The pin's publication id is not a positive integer")
    tgt = pin["target"]
    if not (isinstance(tgt, dict) and isinstance(tgt.get("as_of_session"), str)):
        raise ValueError("The pin's target has no as-of session")
    if not isinstance(pin["evidence"], dict):
        raise ValueError("The pin's evidence quality is not an object")
    sha = pin.get("sha256")
    if not (isinstance(sha, str) and len(sha) == 64 and all(c in "0123456789abcdef" for c in sha)):
        raise ValueError("The pin lacks the exact publication sha256")
    daily = pin.get("daily")
    if not isinstance(daily, dict):
        raise ValueError("The pin does not name the daily data it is for")
    for k in DAILY_KEYS:
        if k == "daily_generation":
            if not (isinstance(daily.get(k), int) and not isinstance(daily.get(k), bool) and daily[k] > 0):
                raise ValueError("The pin's daily generation is not a positive integer")
        elif not (isinstance(daily.get(k), str) and daily[k]):
            raise ValueError(f"The pin's daily part lacks {k}")
    if daily["session"] != tgt["as_of_session"]:
        raise ValueError("The pin's daily session is not its map's as-of session")
    return json.loads(canonical(pin))                    # a private deep copy


def _stat(path):
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino, st.st_dev)


class Admission:
    """A pin admitted for one daily identity, with its own consumer (immutable once made)."""
    __slots__ = ("token", "identity", "root", "pin_path", "pin_sig", "pin", "consumer")

    def __init__(self, identity, root, pin_path, pin_sig, pin):
        self.token = next(_tokens)
        self.identity, self.root, self.pin_path, self.pin_sig, self.pin = identity, root, pin_path, pin_sig, pin
        expected = {k: pin[k] for k in EXPECTED_KEYS}
        expected["min_publication_id"] = pin["publication_id"]
        if pin.get("sha256"):
            expected["sha256"] = pin["sha256"]
        self.consumer = Consumer(root, expected)


class OfflineAtlas:
    """The Atlas routes' one source on this branch. State is one immutable tuple swapped under a short lock:
    (identity, unused, admission, result, pin_note, highest, last_good). `identity` carries the gate receipt. `result` is (token, status) of the last
    check of `admission`; `pin_note` is why no pin is admitted; `highest` the highest publication id ever served."""

    def __init__(self, control: Path = CONTROL, clock=lambda: datetime.now(timezone.utc)):
        self.control = Path(control)
        self.clock = clock
        self._lock = threading.Lock()
        self._seen = None                      # (control stat signature, parsed control)
        self._state = (None, None, None, None, None, 0, None)

    # ---- control (stat-cached, like atlas.Store's switch) -------------------------------------------------
    def control_state(self):
        sig = _stat(self.control)
        if sig is None:
            return False, None, None
        seen = self._seen
        if seen is None or seen[0] != sig:
            seen = (sig, read_control(self.control))
            self._seen = seen
        return seen[1]

    # ---- engine side ------------------------------------------------------------------------------------
    def daily_gate(self, identity: dict, expose):
        """Withdraw the current view, then expose the new daily data (engine thread, before the bundle is visible).
        `identity`: {"session", "daily_generation", "source_fingerprint", "model_version"}, all already known to the
        engine (the daily snapshot's own input fingerprint and model). The gate adds a fresh random receipt."""
        identity = {**json.loads(canonical(identity)), "receipt": secrets.token_hex(16)}
        with self._lock:
            _, _, _, _, _, highest, last_good = self._state
            self._state = (identity, None, None, None, None, highest, last_good)
            expose()

    def refresh(self):
        """Engine thread only, after the step and outside its lock: admit a pin whose daily part equals the current
        gate, withdraw a changed or missing one, and check the admitted view (reads the body once per change)."""
        enabled, root, pin_path = self.control_state()
        snap = self._state
        identity, adm = snap[0], snap[2]
        if not enabled or identity is None:
            return
        sig = _stat(pin_path)
        if adm is None or adm.pin_sig != sig or adm.root != root or adm.pin_path != pin_path:
            adm, note = self._admit(identity, root, pin_path, sig)
            with self._lock:
                cur = self._state
                if cur[0] is not identity:
                    return                                     # a daily gate ran meanwhile: nothing admitted
                self._state = (cur[0], cur[1], adm, None, note, cur[5], cur[6])
            if adm is None:
                return
        self._check_and_commit(adm)

    def _admit(self, identity, root, pin_path, sig):
        if sig is None:
            return None, ("waiting", f"No engineering pin has been supplied for the daily data of {identity['session']} "
                                     f"(gate receipt {identity['receipt']}, generation {identity['daily_generation']}).")
        try:
            with open(pin_path, "rb") as f:
                raw = f.read(MAX_PIN + 1)
            if len(raw) > MAX_PIN:
                raise ValueError("The pin is too large")
            pin = check_pin(json.loads(raw.decode("utf-8")))
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            return None, ("failed", f"The pin could not be used ({exc if isinstance(exc, ValueError) else type(exc).__name__}).")
        if _stat(pin_path) != sig:
            return None, ("pending", "The pin changed while it was read; it is read again on the next check.")
        bad = self._daily_refusal(pin, identity)
        if bad:
            return None, bad
        return Admission(identity, root, pin_path, sig, pin), None

    # ---- checks ---------------------------------------------------------------------------------------------
    @staticmethod
    def _daily_refusal(pin, identity):
        """The pin's daily part against the current gate, exactly; (state, detail) or None."""
        d = pin["daily"]
        if d["session"] > identity["session"]:
            return ("stale", f"The pin names a later session ({d['session']}) than the daily data ({identity['session']}).")
        if d["session"] < identity["session"]:
            return ("stale", f"The pin is for {d['session']}; the daily data is now {identity['session']}. A new pin is needed.")
        if d["source_fingerprint"] != identity.get("source_fingerprint") or d["model_version"] != identity.get("model_version"):
            return ("stale", "The pin was computed from other daily data than the data now published "
                             f"(pin {d['source_fingerprint'][:12]}, daily {str(identity.get('source_fingerprint'))[:12]}). "
                             "A new pin is needed.")
        if d["receipt"] != identity["receipt"] or d["daily_generation"] != identity["daily_generation"]:
            return ("stale", "The pin was written for an earlier daily publication; it is never reused. The verifier "
                             f"has to write a new pin for gate receipt {identity['receipt']}, generation "
                             f"{identity['daily_generation']}.")
        return None

    def _check(self, adm, highest):
        """(code, body, status) of the admitted view, read through the consumer. No lock held."""
        bad = self._daily_refusal(adm.pin, adm.identity)
        if bad:
            return 503, None, {"state": bad[0], "detail": bad[1]}
        code, body, st = adm.consumer._reply()
        if code != 200:
            return 503, None, {"state": st["state"], "detail": st["detail"]}
        pid = st.get("publication_id")
        if pid != adm.pin["publication_id"]:
            return 503, None, {"state": "stale", "detail": f"The view holds publication {pid}, not the pinned "
                                                           f"publication {adm.pin['publication_id']}."}
        if pid < highest:
            return 503, None, {"state": "stale", "detail": f"Publication {pid} is superseded by publication {highest}."}
        try:
            at = datetime.fromisoformat(st["published_at"])
            future = at.tzinfo is None or at - self.clock() > FUTURE_SKEW
        except (TypeError, ValueError):
            future = True
        if future:
            return 503, None, {"state": "failed", "detail": "The view's publication time is missing or in the future."}
        idn = adm.identity
        status = {**st, "detail": f"Offline map, publication {pid}, for {idn['session']}. {adm.pin['label']}",
                  "label": adm.pin["label"], "target": st.get("target"),
                  "daily": {"session": idn["session"], "daily_generation": idn["daily_generation"],
                            "receipt": idn["receipt"]}}
        return 200, body, status

    def _overtaken(self, adm):
        """Why `adm` may no longer be used: the control is off or names another view or pin, the pin changed or
        vanished, or a gate withdrew it. Two stats and a memory read, no lock; None when it still holds."""
        enabled, root, pin_path = self.control_state()
        if not enabled:
            return {"state": "disabled", "detail": "The offline Atlas view is switched off."}
        if adm.root != root or adm.pin_path != pin_path:
            return {"state": "pending", "detail": "The control names another view or pin; it is checked on the next refresh."}
        if _stat(adm.pin_path) != adm.pin_sig:
            return {"state": "pending", "detail": "The pin changed or was removed; the map is withdrawn until the new "
                                                  "pin is checked."}
        if self._state[2] is not adm:
            return {"state": "stale", "detail": "The daily data changed while the map was read."}
        return None

    def _check_and_commit(self, adm):
        """Check `adm`, then commit and return the result only if nothing overtook it meanwhile: (code, body, status).
        An overtaken read commits nothing and is refused (503)."""
        code, body, status = self._check(adm, self._state[5])
        bad = self._overtaken(adm)
        if bad:
            return 503, None, bad
        with self._lock:
            cur = self._state
            if cur[2] is not adm:
                return 503, None, {"state": "stale", "detail": "The daily data changed while the map was read."}
            highest, last_good = cur[5], cur[6]
            if code == 200:
                highest = max(highest, status["publication_id"])
                last_good = {"last_session": status.get("last_session"), "published_at": status.get("published_at"),
                             "publication_id": status["publication_id"]}
            self._state = (cur[0], cur[1], cur[2], (adm.token, canonical(status)), cur[4], highest, last_good)
        return code, body, status

    # ---- read side ------------------------------------------------------------------------------------------
    def _refusal(self, snap, enabled):
        """A memory-only refusal status, or None when the admitted view's own check decides."""
        identity, _, adm, _, note, _, _ = snap
        if not enabled:
            return {"state": "disabled", "detail": "The offline Atlas view is switched off."}
        if identity is None:
            return {"state": "waiting", "detail": "Waiting for the daily publication."}
        if adm is None:
            if note:
                return {"state": note[0], "detail": note[1], "daily": self._gate_view(identity)}
            return {"state": "pending", "detail": f"Checking the engineering pin for the daily data of {identity['session']}.",
                    "daily": self._gate_view(identity)}
        return None

    @staticmethod
    def _gate_view(identity):
        """What the verifier's operator needs from the current gate (anti-replay only, never truth)."""
        return {"session": identity["session"], "daily_generation": identity["daily_generation"],
                "receipt": identity["receipt"]}

    @staticmethod
    def _with_last_good(st, snap):
        return {**st, "last_good": dict(snap[6]) if snap[6] else None}

    def serve(self):
        """(http status, body) for GET /api/rotation/atlas: the validated bytes of the pinned publication, else 503."""
        enabled, _, _ = self.control_state()
        snap = self._state
        bad = self._refusal(snap, enabled)
        if bad is None:
            adm = snap[2]
            bad = self._overtaken(adm)
            if bad is None:
                code, body, st = self._check_and_commit(adm)
                if code == 200:
                    bad = self._overtaken(adm)                  # once more, just before the bytes leave
                    if bad is None:
                        return 200, body
                else:
                    bad = st
        st = self._with_last_good(bad, self._state)
        return 503, {"error": "The Atlas map is not current.", "atlas": st}

    def effective_status(self):
        """Memory plus two stats: the refusal, or the last check of the admitted view while it still holds."""
        enabled, _, _ = self.control_state()
        snap = self._state
        bad = self._refusal(snap, enabled)
        if bad is None:
            adm, result = snap[2], snap[3]
            bad = self._overtaken(adm)
            if bad is None:
                if result is None or result[0] != adm.token:
                    bad = {"state": "pending", "detail": "Checking the pinned view."}
                else:
                    return self._with_last_good(json.loads(result[1]), snap)
        return self._with_last_good(bad, snap)

    def readiness(self):
        """atlas.Store.readiness keys plus the publication identity, digest, label and last session. Memory only."""
        st = self.effective_status()
        lg = st.get("last_good")
        return {"state": st.get("state"), "model_version": st.get("model_version"),
                "source_fingerprint": st.get("source_fingerprint"), "published_at": st.get("published_at"),
                "publication_id": st.get("publication_id"), "bytes": st.get("bytes"), "sha256": st.get("sha256"),
                "producer": st.get("producer"), "last_session": st.get("last_session"), "label": st.get("label"),
                "detail": st.get("detail"), "retry": st.get("retry"),
                "last_good": {k: lg.get(k) for k in ("last_session", "published_at")} if lg else None}


ROUTE = OfflineAtlas()


def dumps(obj) -> bytes:
    return json.dumps(obj, separators=(",", ":")).encode()


def reply(parts, route=None):
    """GET /api/rotation/atlas and /api/rotation/atlas/status (api.handle delegates here). Never computes."""
    route = route or ROUTE
    if parts == ["atlas", "status"]:
        return 200, dumps({"atlas": route.effective_status()})
    if parts != ["atlas"]:
        return 404, dumps({"error": "Unknown rotation endpoint."})
    code, body = route.serve()
    return (code, body) if code == 200 else (code, dumps(body))
