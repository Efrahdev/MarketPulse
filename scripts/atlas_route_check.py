"""Native QA for the Atlas routes on the offline view (draft PR 29). ENGINEERING FIXTURE ONLY; not an operational step.

Runs the shipped route code (api.handle -> atlas_route) and the packaged control (atlas_view_control) in this one
process, against a published offline view and pins written by the verifier (atlas_offline_proof.py verify). It
starts no server, opens no live database, writes nothing in the repository, and uses a control file and pins in the
--work folder you name (outside the repository), never config/atlas_view.local.json. The old in-process producer's
compute, warm-start and database calls are forbidden while the route runs (an attempt fails the check).

The daily publication is simulated with the engine's own call, OfflineAtlas.daily_gate(identity, expose), for the
pin's session (or --session). Steps, each printed PASS or FAIL:
  1 default off: the route refuses "disabled" before the control exists
  2 a pin written BEFORE the daily gate is never promoted (stale)
  3 a pin the verifier writes AFTER the gate is admitted: GET 200, its bytes equal the view's current body, and the
    status route and /api/version readiness name the same publication, sha256 and bytes (memory only)
  4 disable: refused at once; re-enable: the same map again; deleting the control: refused
  5 a changed same-day daily: the map is refused inside the gate before the new daily data is exposed, and stays
    refused with the old pin; a pin the verifier writes after that gate recovers it

Usage (PC, project root, a SEPARATE clone or the branch checkout; <private> is outside the repository). Pass the
same arguments as `atlas_offline_proof.py verify` after --, without --pin-out (this script adds its own):
  .\\.venv\\Scripts\\python.exe -B scripts\\atlas_route_check.py --work <private>\\route_qa -- ^
      --db <immutable copy>.duckdb --through 2026-12-11 --assume-current-reference ^
      --manifest-sha256 <pinned manifest sha256> --out <private>\\atlas_view --publication-id <id from fixture>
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

    def write_pin(self):
        """The verifier writes a fresh pin from inputs it recomputes itself (never copied from the view)."""
        a = self.args
        if a.synthetic:
            rc = self.proof.main(["synthetic", "--out", str(self.work / "synthetic_view"), "--pin-out", str(self.pin)])
        else:
            rc = self.proof.main(["verify", *a.verify, "--pin-out", str(self.pin)])
        if rc != 0:
            raise SystemExit(f"FAIL the verifier did not write a pin (exit {rc})")
        return json.loads(self.pin.read_text(encoding="utf-8"))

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

    def gate(self, session, generation, expose=lambda: None):
        self.route.daily_gate({"session": session, "daily_generation": generation}, expose)

    def refresh(self):
        for p in self.patches:
            p.start()
        try:
            self.route.refresh()
        finally:
            for p in self.patches:
                p.stop()

    # ---- the steps ----------------------------------------------------------------------------------------
    def run(self):
        self.work.mkdir(parents=True, exist_ok=True)
        for f in (self.control, self.pin):
            if f.exists():
                f.unlink()
        root = self.view_root()
        code, _, st, _ = self.get()
        self.step("1 default off", code == 503 and st["state"] == "disabled", st["state"])

        pin = self.write_pin()                           # written before the daily gate
        session = self.args.session or pin["target"]["as_of_session"]
        if self.ctl.main(["enable", "--view-root", str(root), "--pin", str(self.pin)], control=self.control) != 0:
            raise SystemExit("FAIL the control could not be enabled")
        self.gate(session, 1)
        self.refresh()
        code, _, st, _ = self.get()
        self.step("2 pin from before the daily gate never promoted", code == 503 and st["state"] == "stale",
                  st.get("detail", ""))

        pin = self.write_pin()                           # written after the gate
        self.refresh()
        code, body, st, ready = self.get()
        current = json.loads((root / "CURRENT").read_text(encoding="utf-8"))["view"]
        on_disk = (root / "views" / current / "body.json").read_bytes()
        sha = hashlib.sha256(body).hexdigest() if code == 200 else None
        ok = (code == 200 and body == on_disk and ready["state"] == "ready" and st["state"] == "ready"
              and ready["publication_id"] == pin["publication_id"] == st["publication_id"]
              and ready["sha256"] == sha == st["sha256"] and ready["bytes"] == len(body))
        self.step("3 fresh pin admitted; GET, status and readiness agree", ok,
                  f"GET {code}, publication {ready['publication_id']}, {ready['bytes']} bytes, sha256 {str(sha)[:12]}")
        if code == 200:
            P = json.loads(body)
            print(f"     map {P['freezes'][0]['session']} .. {P['freezes'][-1]['session']}, {len(P['sectors'])} sectors;"
                  f" label: {ready['label']}")

        self.ctl.main(["disable"], control=self.control)
        c1 = self.get()[0]
        self.ctl.main(["enable", "--view-root", str(root), "--pin", str(self.pin)], control=self.control)
        c2, b2, _, _ = self.get()
        self.control.unlink()
        c3, _, st3, _ = self.get()
        self.ctl.main(["enable", "--view-root", str(root), "--pin", str(self.pin)], control=self.control)
        self.step("4 disable, re-enable, delete control", (c1, c2, c3, st3["state"]) == (503, 200, 503, "disabled")
                  and b2 == body, f"{c1} {c2} {c3}")

        seen = []
        self.gate(session, 2, expose=lambda: seen.append(self.get()[0]))
        self.refresh()
        code_old, _, st_old, _ = self.get()
        self.write_pin()
        self.refresh()
        code_new, body_new, _, _ = self.get()
        self.step("5 changed same-day daily: withdrawn before exposure, recovered by a new pin",
                  seen == [503] and code_old == 503 and st_old["state"] == "stale" and code_new == 200
                  and body_new == on_disk, f"inside gate {seen}, old pin {code_old}, new pin {code_new}")

        self.step("old producer never called", not self.trap.called)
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
    if not args.synthetic and ("--out" not in verify or "--publication-id" not in verify or "--pin-out" in verify):
        print("REFUSED: pass the verify arguments after --, with --out and --publication-id and without --pin-out")
        return 2
    return Check(args).run()


if __name__ == "__main__":
    sys.exit(main())
