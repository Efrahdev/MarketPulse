"""Native QA for the Atlas routes on the offline view (draft PR 29). ENGINEERING FIXTURE ONLY; not an operational step.

Runs the shipped route code (api.handle -> atlas_route) and the packaged control (atlas_view_control) in this one
process, against a published offline view and pins written by the verifier (atlas_offline_proof.py verify). It
starts no server, opens no live database, writes nothing in the repository, and uses a control file and pins in the
--work folder you name (outside the repository), never config/atlas_view.local.json. The old in-process producer's
compute, warm-start and database calls are forbidden while the route runs (an attempt fails the check).

The daily publication is simulated with the engine's own call, OfflineAtlas.daily_gate(identity, expose). The
identity stands in for Engine.daily's: the pin's session and the Rotation daily fingerprint and model recomputed here
with the engine's own functions on the same copy (synthetic: a fixed stand-in). The verifier recomputes them again in
its own run; the receipt and generation it needs are read from the route's status, as an operator would. Steps:
  1 default off: the route refuses "disabled" before the control exists
  2 a pin written for no gate (stale receipt) is refused
  3 a pin the verifier writes for the current gate is admitted: GET 200, its bytes equal the view's current body,
    and the status route and /api/version readiness name the same publication, sha256 and bytes
  4 disable, re-enable, delete control: refused at once each time, the same map again after re-enabling
  5 a changed same-day daily: refused inside the gate before the new data is exposed; the old pin, even rewritten
    byte for byte after the gate, stays refused; a pin computed for other daily data is refused
  6 a pin the verifier writes for the new gate recovers the map
  7 the pin changed (another publication id) or removed with no refresh: GET and readiness refuse at once
  8 a GET held after its check while the control is disabled returns 503, and the next GET too; recovery after
  9 the old producer was never called

Usage (PC, project root, a SEPARATE clone or the branch checkout; <private> is outside the repository). Pass the
same arguments as `atlas_offline_proof.py verify` after --, without --pin-out (this script adds its own):
  .\\.venv\\Scripts\\python.exe -B scripts\\atlas_route_check.py --work <private>\\route_qa -- ^
      --db <immutable copy>.duckdb --through 2026-12-11 --assume-current-reference ^
      --manifest-sha256 <pinned manifest sha256> --out <private>\\atlas_view --publication-id <id from fixture> ^
      --sha256 <sha256 from fixture>
  (--synthetic instead of the verify arguments runs the same steps on the synthetic panel; no private data.)
Exit codes: 0 all steps passed, 1 a step failed, 2 bad arguments.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))


def forbid_old_producer():
    from market_pulse.intelligence import atlas, atlas_inputs, atlas_publisher, atlas_warmstart
    trap = mock.Mock(side_effect=AssertionError("in-process Atlas producer, warm-start or database read"))
    ps = [mock.patch.object(atlas, n, trap) for n in ("compute", "prepare", "build", "publish", "from_arrays")]
    ps += [mock.patch.object(atlas_warmstart, n, trap) for n in ("load_prefix", "inputs_from", "snapshot", "read_tail")]
    ps += [mock.patch.object(atlas_inputs, "from_database", trap), mock.patch.object(atlas_publisher, "Publisher", trap)]
    return trap, ps


class Check:
    def __init__(self, args):
        import atlas_offline_proof as proof
        import atlas_view_control as control
        from market_pulse.intelligence import atlas_route
        self.proof, self.ctl, self.ar = proof, control, atlas_route
        self.work = Path(args.work).resolve()
        self.control, self.pin = self.work / "atlas_view.local.json", self.work / "atlas_pin.json"
        self.args, self.failed = args, 0
        self.route = atlas_route.OfflineAtlas(self.control)
        self.trap, self.patches = forbid_old_producer()
        try:
            from market_pulse.intelligence import api
            self.handle = lambda path: api.handle(path, {}, date.today(), api.Published())
            print("route: api.handle (the shipped dispatcher)")
        except ImportError as exc:                      # no DuckDB package here: the route module directly
            self.handle = lambda path: atlas_route.reply(path.split("/")[3:], self.route)
            print(f"route: atlas_route.reply (api.handle not importable here: {exc})")

    # ---- helpers ------------------------------------------------------------------------------------------
    def step(self, name, ok, detail=""):
        print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
        self.failed += not ok

    def gate_values(self):
        d = self.route.effective_status().get("daily") or {}
        return d.get("daily_generation") or 1, d.get("receipt") or "0" * 32

    def write_pin(self, gate=None):
        """The verifier writes a fresh pin from inputs it recomputes itself, for the gate the status shows."""
        a = self.args
        gen, receipt = gate or self.gate_values()
        extra = ["--daily-generation", str(gen), "--gate-receipt", receipt, "--pin-out", str(self.pin)]
        if a.synthetic:
            rc = self.proof.main(["synthetic", "--out", str(self.work / "synthetic_view"), *extra])
        else:
            rc = self.proof.main(["verify", *a.verify, *extra])
        if rc != 0:
            raise SystemExit(f"FAIL the verifier did not write a pin (exit {rc})")
        return json.loads(self.pin.read_text(encoding="utf-8"))

    def engine_identity(self, generation, session):
        """Stand-in for Engine.daily's identity (the engine's own functions on the same copy)."""
        a = self.args
        if a.synthetic:
            daily = self.proof.synthetic_daily_identity(self.proof.synthetic_inputs())
        else:
            v = a.verify
            daily = self.proof.rotation_daily_identity(v[v.index("--db") + 1], date.fromisoformat(session))
        return {**daily, "session": session, "daily_generation": generation}

    def view_root(self):
        if self.args.synthetic:
            return self.work / "synthetic_view"
        out = self.args.verify[self.args.verify.index("--out") + 1]
        return Path(out).resolve()

    def get(self):
        with mock.patch.object(self.ar, "ROUTE", self.route):
            for p in self.patches:
                p.start()
            try:
                code, body = self.handle("/api/rotation/atlas")
                scode, sbody = self.handle("/api/rotation/atlas/status")
                ready = self.ar.ROUTE.readiness()             # what /api/version carries as "atlas"
            finally:
                for p in self.patches:
                    p.stop()
        st = json.loads(sbody)["atlas"]
        return code, body, (st if scode == 200 else {"state": f"status route {scode}"}), ready

    def gate(self, identity, expose=lambda: None):
        self.route.daily_gate(identity, expose)

    def refresh(self):
        for p in self.patches:
            p.start()
        try:
            self.route.refresh()
        finally:
            for p in self.patches:
                p.stop()

    def enable(self, root):
        if self.ctl.main(["enable", "--view-root", str(root), "--pin", str(self.pin)], control=self.control) != 0:
            raise SystemExit("FAIL the control could not be enabled")

    # ---- the steps ----------------------------------------------------------------------------------------
    def run(self):
        self.work.mkdir(parents=True, exist_ok=True)
        for f in (self.control, self.pin):
            if f.exists():
                f.unlink()
        root = self.view_root()
        code, _, st, _ = self.get()
        self.step("1 default off", code == 503 and st["state"] == "disabled", st["state"])

        pin = self.write_pin(gate=(1, "f" * 32))         # for no gate the app has drawn
        session = self.args.session or pin["target"]["as_of_session"]
        self.enable(root)
        identity = self.engine_identity(1, session)
        self.gate(identity)
        self.refresh()
        code, _, st, _ = self.get()
        self.step("2 pin for another gate refused", code == 503 and st["state"] == "stale", st.get("detail", ""))

        pin = self.write_pin()                           # for the gate the status shows
        self.refresh()
        code, body, st, ready = self.get()
        current = json.loads((root / "CURRENT").read_text(encoding="utf-8"))["view"]
        on_disk = (root / "views" / current / "body.json").read_bytes()
        sha = hashlib.sha256(body).hexdigest() if code == 200 else None
        ok = (code == 200 and body == on_disk and ready["state"] == "ready" and st["state"] == "ready"
              and ready["publication_id"] == pin["publication_id"] == st["publication_id"]
              and ready["sha256"] == sha == st["sha256"] == pin["sha256"] and ready["bytes"] == len(body))
        self.step("3 pin for the current gate admitted; GET, status and readiness agree", ok,
                  f"GET {code}, publication {ready['publication_id']}, {ready['bytes']} bytes, sha256 {str(sha)[:12]}")
        if code == 200:
            P = json.loads(body)
            print(f"     map {P['freezes'][0]['session']} .. {P['freezes'][-1]['session']}, {len(P['sectors'])} sectors;"
                  f" label: {ready['label']}")

        self.ctl.main(["disable"], control=self.control)
        c1, _, s1, r1 = self.get()
        self.enable(root)
        c2, b2, _, _ = self.get()
        self.control.unlink()
        c3, _, st3, _ = self.get()
        self.enable(root)
        self.step("4 disable, re-enable, delete control",
                  (c1, r1["state"], c2, c3, st3["state"]) == (503, "disabled", 200, 503, "disabled") and b2 == body,
                  f"{c1} {c2} {c3}")

        old_bytes = self.pin.read_bytes()
        seen = []
        self.gate(self.engine_identity(2, session), expose=lambda: seen.append(self.get()[0]))
        self.refresh()
        c_old = self.get()[0]
        self.pin.write_bytes(old_bytes)                  # the identical old pin, rewritten after the gate
        self.refresh()
        c_copy, _, st_copy, _ = self.get()
        forged = json.loads(old_bytes)
        gen, receipt = self.gate_values()
        forged["daily"] = {**forged["daily"], "daily_generation": gen, "receipt": receipt,
                           "source_fingerprint": "0" * 24}  # current gate, other daily data
        self.pin.write_text(json.dumps(forged), encoding="utf-8")
        self.refresh()
        c_src, _, st_src, _ = self.get()
        self.step("5 changed same-day daily: withdrawn before exposure; old or foreign pins refused",
                  seen == [503] and c_old == 503 and c_copy == 503 and st_copy["state"] == "stale"
                  and c_src == 503 and "other daily data" in st_src.get("detail", ""),
                  f"inside gate {seen}, old {c_old}, copied {c_copy}, other source {c_src}")

        self.write_pin()
        self.refresh()
        c6, b6, _, _ = self.get()
        self.step("6 a pin for the new gate recovers the map", c6 == 200 and b6 == on_disk, f"GET {c6}")

        good = self.pin.read_bytes()
        bumped = json.loads(good)
        bumped["publication_id"] += 1
        self.pin.write_text(json.dumps(bumped), encoding="utf-8")
        c7a, _, _, r7a = self.get()                      # no refresh
        self.pin.unlink()
        c7b, _, _, r7b = self.get()
        self.pin.write_bytes(good)
        self.refresh()
        c7c = self.get()[0]
        self.step("7 pin changed or removed: refused at once, before any refresh",
                  (c7a, c7b, c7c) == (503, 503, 200) and r7a["state"] != "ready" and r7b["state"] != "ready",
                  f"changed {c7a}/{r7a['state']}, removed {c7b}/{r7b['state']}, restored {c7c}")

        real, route, ctl, control = self.route._check, self.route, self.ctl, self.control

        def check_then_disable(adm, highest):
            out = real(adm, highest)
            ctl.main(["disable"], control=control)           # disabled while the read is held after its check
            return out
        with mock.patch.object(route, "_check", check_then_disable):
            c8a, _, _, r8 = self.get()
        c8b = self.get()[0]
        self.enable(root)
        self.refresh()
        c8c = self.get()[0]
        self.step("8 a held GET overtaken by a disable is refused; recovery after re-enabling",
                  (c8a, r8["state"], c8b, c8c) == (503, "disabled", 503, 200), f"{c8a} {c8b} {c8c}")

        self.step("9 old producer never called", not self.trap.called)
        print("RESULT:", "all steps passed" if not self.failed else f"{self.failed} step(s) failed")
        return 0 if not self.failed else 1


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    verify = argv[argv.index("--") + 1:] if "--" in argv else []
    own = argv[:argv.index("--")] if "--" in argv else argv
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--work", required=True, help="a folder outside the repository for the control and pins")
    ap.add_argument("--session", help="the daily session to simulate (default: the pin's own session)")
    ap.add_argument("--synthetic", action="store_true", help="the synthetic panel instead of the fixture")
    args = ap.parse_args(own)
    args.verify = verify
    work = Path(args.work).resolve()
    if work == ROOT or ROOT in work.parents:
        print("REFUSED: --work is inside the repository")
        return 2
    if not args.synthetic and ("--out" not in verify or "--publication-id" not in verify or "--sha256" not in verify
                               or "--db" not in verify or any(x in verify for x in ("--pin-out", "--gate-receipt",
                                                                                     "--daily-generation"))):
        print("REFUSED: pass the verify arguments after --, with --db, --out, --publication-id and --sha256, and "
              "without --pin-out, --gate-receipt or --daily-generation (this script supplies those)")
        return 2
    return Check(args).run()


if __name__ == "__main__":
    sys.exit(main())
