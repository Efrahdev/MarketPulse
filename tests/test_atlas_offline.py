"""Forward Atlas offline precompute into a read-only consumer: FIXTURE-ONLY proof (atlas_offline + atlas_view).

Synthetic inputs only, no real data. Covers: canonical parity with atlas.prepare, pinned inputs, monotonic
publication identity, unchanged evidence, equal clocks, every commit fault and its recovery, target supersession,
the consumer's refusals (absent, malformed, truncated, stale, wrong source / digest / model / inputs, superseded,
replaced in place, failed swap), zero kernel calls and no reads outside the view root inside the consumer, the
same GET / status / readiness shape as atlas.Store, and the engineering script's guards."""
from __future__ import annotations

from datetime import datetime, timedelta
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from market_pulse.intelligence import atlas, atlas_offline as off, atlas_view  # noqa: E402
from test_atlas import IST, synthetic  # noqa: E402

M1, M2 = synthetic(N=24, seed=1), synthetic(N=24, seed=2)
AT = datetime(2026, 12, 14, 7, 0, tzinfo=IST)
STEPS = ("write_body", "write_meta", "rename_view", "check_target", "write_pointer", "replace_pointer")


def pins_of(m):
    return {"math": off.math_pins(m), "warmstart": None}


def expected(m):
    """Independent expected pins: recomputed from the inputs and the code, never read from a view."""
    return {"contract": atlas.CONTRACT, "producer": off.PRODUCER, "model_version": atlas.code_version(),
            "source_fingerprint": m.fingerprint, "inputs_digest": off.inputs_digest(pins_of(m)),
            "target": off.target_of(m), "evidence": off.evidence_quality(m, None)}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "view"

    def tearDown(self):
        self.tmp.cleanup()

    def publish(self, m, at=AT, current=None, fault=None):
        t = off.target_of(m)
        return off.publish(m, root=self.root, pins=pins_of(m), evidence=off.evidence_quality(m, None), target=t,
                           current_target=current or (lambda: t), clock=lambda: at, fault=fault)

    def consumer(self, m):
        return atlas_view.Consumer(self.root, expected(m))


class Publish(Base):
    def test_canonical_parity_identity_and_bytes(self):
        out = self.publish(M1)
        self.assertEqual((out["outcome"], out["publication_id"]), ("published", 1))
        code, body = self.consumer(M1).serve()
        self.assertEqual(code, 200)
        P = json.loads(body)
        pub = P.pop("publication")
        canonical = json.loads(atlas.prepare(M1).body_at(AT))
        self.assertEqual(P, canonical)                       # cells, medians and gates exactly as the live code
        self.assertEqual(atlas.encode(P), atlas.prepare(M1).body_at(AT))
        r = self.consumer(M1).readiness()
        self.assertEqual((r["publication_id"], pub["id"]), (1, 1))
        self.assertEqual(r["bytes"], len(body))
        self.assertEqual(r["sha256"], off.sha256_bytes(body))
        self.assertEqual(r["published_at"], P["published_at"])
        self.assertEqual(r["model_version"], P["model"]["version"])
        self.assertEqual(r["model_version"], atlas.code_version())
        self.assertEqual(r["source_fingerprint"], P["source"]["fingerprint"])
        self.assertEqual(pub["inputs_digest"], off.inputs_digest(pins_of(M1)))
        self.assertEqual(pub["target"]["as_of_session"], P["source"]["last"])
        self.assertEqual(pub["evidence"]["label"], "retrospective")

    def test_pins_cover_every_input_array(self):
        base = off.math_pins(M1)
        from dataclasses import replace
        import numpy as np
        changed = {
            "returns": replace(M1, returns=np.where(np.arange(M1.returns.size).reshape(M1.returns.shape) == 99,
                                                    0.5, M1.returns)),
            "universe": replace(M1, eligible=~M1.eligible),
            "membership": replace(M1, sector=np.where(M1.sector == M1.sector[0, 0], "sector:x", M1.sector)),
            "provenance": replace(M1, provenance=("verified",) * len(M1.provenance)),
            "calendar": replace(M1, sessions=tuple(M1.sessions[:-1]) + (M1.sessions[-1] + timedelta(days=1),)),
        }
        for key, m in changed.items():
            self.assertNotEqual(off.math_pins(m)[key], base[key], key)

    def test_same_evidence_publishes_nothing_even_at_a_later_clock(self):
        self.publish(M1)
        out = self.publish(M1, at=AT + timedelta(hours=1))
        self.assertEqual((out["outcome"], out["publication_id"]), ("unchanged", 1))
        self.assertEqual(json.loads(self.consumer(M1).serve()[1])["published_at"], AT.isoformat())

    def test_equal_clocks_different_evidence_get_distinct_monotonic_ids(self):
        self.publish(M1, at=AT)
        out = self.publish(M2, at=AT)                        # the same wall clock
        self.assertEqual(out["publication_id"], 2)
        r = self.consumer(M2).readiness()
        self.assertEqual((r["publication_id"], r["published_at"]), (2, AT.isoformat()))
        self.assertEqual(self.consumer(M1).serve()[0], 503)  # the expected pins name M1: refused, not served

    def test_target_change_before_the_swap_is_refused(self):
        self.publish(M1)
        with self.assertRaises(off.Superseded):
            self.publish(M2, current=lambda: {"as_of_session": "newer"})
        self.assertEqual(off.read_pointer(self.root)["publication_id"], 1)
        self.assertEqual(self.consumer(M1).serve()[0], 200)

    def test_a_held_lock_refuses_a_second_publisher(self):
        self.root.mkdir(parents=True)
        (self.root / off.LOCK).write_text("")
        with self.assertRaises(off.Failed):
            self.publish(M1)
        self.assertIsNone(off.read_pointer(self.root))


class CommitFaults(Base):
    """A fault at any final-commit step leaves CURRENT as it was; the next run recovers with a higher id."""

    def test_every_step_keeps_the_previous_view_and_recovers(self):
        for step in STEPS:
            with self.subTest(step=step):
                shutil.rmtree(self.root, ignore_errors=True)
                self.publish(M1)
                before = self.consumer(M1).serve()

                def boom(s, step=step):
                    if s == step:
                        raise OSError(f"disk fault at {s}")
                with self.assertRaises(off.Failed):
                    self.publish(M2, fault=boom)
                self.assertFalse((self.root / off.LOCK).exists())
                c = self.consumer(M1)
                self.assertEqual(c.serve(), before)          # same bytes, still publication 1
                r = c.readiness()
                self.assertEqual((r["state"], r["publication_id"], r["bytes"]), ("ready", 1, len(before[1])))
                self.assertEqual(self.consumer(M2).serve()[0], 503)   # nothing of M2 is visible
                out = self.publish(M2)                       # recovery
                self.assertEqual(out["outcome"], "published")
                self.assertGreaterEqual(out["publication_id"], 2)
                self.assertEqual(self.consumer(M2).serve()[0], 200)
                self.assertEqual(list(self.root.glob(".tmp-*")), [])
                self.assertFalse((self.root / "CURRENT.tmp").exists())

    def test_fault_on_the_first_publication_leaves_nothing_served(self):
        def boom(s):
            if s == "replace_pointer":
                raise OSError("fault")
        with self.assertRaises(off.Failed):
            self.publish(M1, fault=boom)
        code, body = self.consumer(M1).serve()
        self.assertEqual((code, body["atlas"]["state"]), (503, "waiting"))

    def test_an_orphan_view_never_has_its_id_reused(self):
        self.publish(M1)

        def boom(s):
            if s == "check_target":
                raise OSError("fault after the rename")
        with self.assertRaises(off.Failed):
            self.publish(M2, fault=boom)                     # leaves views/2-... unreferenced
        self.assertEqual(self.publish(M2)["publication_id"], 3)


class Refusals(Base):
    """The consumer serves nothing it cannot fully validate against independent expected pins."""

    def setUp(self):
        super().setUp()
        self.publish(M1)
        self.ptr = off.read_pointer(self.root)
        self.view = self.root / "views" / self.ptr["view"]

    def refused(self, consumer, state=None, why=None):
        code, body = consumer.serve()
        self.assertEqual(code, 503)
        self.assertIsInstance(body, dict)
        if state:
            self.assertEqual(body["atlas"]["state"], state)
        if why:
            self.assertIn(why, body["atlas"]["detail"])
        r = consumer.readiness()
        self.assertNotEqual(r["state"], "ready")
        self.assertIsNone(r["publication_id"])               # a refused view's identity is never offered as current
        return body["atlas"]

    def write_view(self, pid, body: bytes, meta_over=None):
        sha = off.sha256_bytes(body)
        meta = json.loads((self.view / "meta.json").read_bytes())
        meta.update({"publication_id": pid, "bytes": len(body), "sha256": sha, **(meta_over or {})})
        name = f"{pid}-{sha[:12]}"
        d = self.root / "views" / name
        d.mkdir()
        (d / "body.json").write_bytes(body)
        (d / "meta.json").write_bytes(off.canonical(meta))
        (self.root / "CURRENT").write_bytes(off.canonical({"publication_id": pid, "view": name, "sha256": sha,
                                                           "bytes": len(body)}))

    def test_absent(self):
        st = self.refused(atlas_view.Consumer(Path(self.tmp.name) / "nothing", expected(M1)), "waiting")
        self.assertIsNone(st["last_good"])

    def test_malformed_pointer(self):
        (self.root / "CURRENT").write_bytes(b"{not json")
        self.refused(self.consumer(M1), "failed", "pointer is malformed")

    def test_failed_swap_pointer_to_a_missing_view(self):
        shutil.rmtree(self.view)
        self.refused(self.consumer(M1), "failed", "missing")

    def test_truncated(self):
        body = (self.view / "body.json").read_bytes()
        (self.view / "body.json").write_bytes(body[:-10])
        self.refused(self.consumer(M1), "failed", "truncated")

    def test_wrong_digest_same_length(self):
        body = bytearray((self.view / "body.json").read_bytes())
        i = body.index(b'"cells"') + 20
        body[i] = ord("1") if body[i] != ord("1") else ord("2")
        (self.view / "body.json").write_bytes(bytes(body))
        self.refused(self.consumer(M1), "failed", "digest")

    def test_malformed_body_with_consistent_digests(self):
        self.write_view(2, b"{this is not json")
        self.refused(self.consumer(M1), "failed", "body is malformed")

    def test_wrong_model(self):
        self.refused(atlas_view.Consumer(self.root, {**expected(M1), "model_version": "0" * 64}), "failed", "model version")

    def test_wrong_source(self):
        self.refused(atlas_view.Consumer(self.root, {**expected(M1), "source_fingerprint": M2.fingerprint}), "failed", "another source")

    def test_wrong_inputs(self):
        self.refused(atlas_view.Consumer(self.root, {**expected(M1), "inputs_digest": "f" * 64}), "failed", "pinned inputs")

    def test_wrong_body_sha(self):
        self.refused(atlas_view.Consumer(self.root, {**expected(M1), "sha256": "a" * 64}), "failed", "not the expected one")

    def test_stale_target(self):
        self.refused(atlas_view.Consumer(self.root, {**expected(M1), "target": {"as_of_session": "2099-01-01"}}),
                     "stale", "as-of target")

    def test_body_and_metadata_disagree(self):
        P = json.loads((self.view / "body.json").read_bytes())
        P["publication"]["inputs_digest"] = "e" * 64
        self.write_view(2, atlas.encode(P))
        self.refused(self.consumer(M1), "failed", "not the same")

    def test_superseded_and_replaced_in_place(self):
        c = self.consumer(M2)
        old_ptr = (self.root / "CURRENT").read_bytes()
        self.publish(M2)
        self.assertEqual(c.serve()[0], 200)                  # publication 2 validated
        c.expect(expected(M1))
        (self.root / "CURRENT").write_bytes(old_ptr)         # a pointer rolled back to publication 1
        st = self.refused(c, "stale", "superseded by publication 2")
        self.assertEqual(st["last_good"]["publication_id"], 2)  # dated record only; publication 1 is not served
        c2 = atlas_view.Consumer(self.root, {**expected(M1), "min_publication_id": 2})
        self.refused(c2, "stale", "older than the expected")
        c.expect(expected(M2))
        # same id as the highest validated, other bytes: a publication never changes
        body = (self.root / "views" / self.ptr["view"] / "body.json").read_bytes()
        self.write_view(2, body.replace(b'"id":1', b'"id":2', 1),
                        {"publication_id": 2})
        self.refused(c, "failed", "replaced in place")

    def test_recovers_once_a_valid_view_is_back(self):
        good = (self.root / "CURRENT").read_bytes()
        c = self.consumer(M1)
        (self.root / "CURRENT").write_bytes(b"garbage")
        self.refused(c, "failed")
        (self.root / "CURRENT").write_bytes(good)
        self.assertEqual(c.serve()[0], 200)


def clone_view(root, src_ptr, pid):
    """A second, fully valid view of the same evidence under a new id (for races between valid publications)."""
    src = Path(root) / "views" / src_ptr["view"]
    P = json.loads((src / "body.json").read_bytes())
    P["publication"]["id"] = pid
    body = atlas.encode(P)
    sha = off.sha256_bytes(body)
    meta = json.loads((src / "meta.json").read_bytes())
    meta.update({"publication_id": pid, "bytes": len(body), "sha256": sha})
    name = f"{pid}-{sha[:12]}"
    d = Path(root) / "views" / name
    d.mkdir()
    (d / "body.json").write_bytes(body)
    (d / "meta.json").write_bytes(off.canonical(meta))
    return off.canonical({"publication_id": pid, "view": name, "sha256": sha, "bytes": len(body)})


class Races(Base):
    """Deterministic barriers between a validation that has returned and its commit."""

    def gate_first_validation(self, c):
        """Wrap c._validate: the first call returns its result, then waits until the test releases it."""
        returned, release, real, calls = threading.Event(), threading.Event(), c._validate, []

        def gated(*a):
            entry = real(*a)
            calls.append(entry["pid"])
            if len(calls) == 1:
                returned.set()
                self.assertTrue(release.wait(10))
            return entry
        c._validate = gated
        return returned, release, calls

    def late(self, c):
        out = {}
        t = threading.Thread(target=lambda: out.setdefault("reply", c._reply()))
        t.start()
        return t, out

    def test_expect_between_validation_and_commit_never_serves_or_caches_the_old_view(self):
        self.publish(M1)
        c = self.consumer(M1)
        returned, release, _ = self.gate_first_validation(c)
        t, out = self.late(c)
        self.assertTrue(returned.wait(10))               # A validated, not yet committed; CURRENT still names A
        c.expect({**expected(M1), "target": {**off.target_of(M1), "as_of_session": "2099-01-01"}})
        release.set()
        t.join(10)
        code, body, st = out["reply"]
        self.assertEqual((code, st["state"]), (503, "stale"))      # judged again under the new pins
        r = c.readiness()
        self.assertEqual((r["state"], r["publication_id"]), ("stale", None))
        self.assertIsNone(c._state[3])                    # nothing of A was cached for the new epoch

    def test_a_late_old_validation_cannot_reinstall_or_downgrade_a_newer_one(self):
        self.publish(M1)
        ptr1 = (self.root / "CURRENT").read_bytes()
        ptr2 = clone_view(self.root, off.read_pointer(self.root), 2)
        c = self.consumer(M1)
        returned, release, _ = self.gate_first_validation(c)
        t, out = self.late(c)
        self.assertTrue(returned.wait(10))               # publication 1 validated, commit pending
        (self.root / "CURRENT").write_bytes(ptr2)
        self.assertEqual(c.readiness()["publication_id"], 2)       # publication 2 validated and committed
        release.set()
        t.join(10)
        code, _, st = out["reply"]
        self.assertEqual((code, st["state"]), (503, "stale"))
        self.assertIn("superseded by publication 2", st["detail"])
        r = c.readiness()
        self.assertEqual((r["state"], r["publication_id"]), ("ready", 2))
        (self.root / "CURRENT").write_bytes(ptr1)          # and a pointer rolled back is refused, not served
        self.assertEqual(c.serve()[0], 503)

    def gate_first_hit(self, c):
        """Wrap c._hit: the first call that returns True pauses right after returning, before the state check."""
        returned, release, real, hits = threading.Event(), threading.Event(), c._hit, []

        def gated(*a):
            ok = real(*a)
            if ok:
                hits.append(1)
                if len(hits) == 1:
                    returned.set()
                    self.assertTrue(release.wait(10))
            return ok
        c._hit = gated
        return returned, release

    def test_a_paused_warm_hit_never_returns_the_old_view_after_a_newer_one_is_accepted(self):
        self.publish(M1)
        ptr2 = clone_view(self.root, off.read_pointer(self.root), 2)
        c = self.consumer(M1)
        self.assertEqual(c.readiness()["publication_id"], 1)          # warm: A/id 1 cached
        returned, release = self.gate_first_hit(c)
        t, out = self.late(c)
        self.assertTrue(returned.wait(10))                            # A's warm hit returned true, check pending
        (self.root / "CURRENT").write_bytes(ptr2)
        done = {}
        t2 = threading.Thread(target=lambda: done.setdefault("r", c.readiness()))
        t2.start()
        t2.join(10)
        self.assertEqual(done["r"]["publication_id"], 2)              # B/id 2 accepted on another thread
        release.set()
        t.join(10)
        code, body, st = out["reply"]
        if code == 200:
            self.assertEqual(json.loads(body)["publication"]["id"], 2)   # retried onto B, never A
            self.assertEqual(st["publication_id"], 2)
        else:
            self.assertNotEqual(st.get("publication_id"), 1)
        r = c.readiness()
        self.assertEqual((r["state"], r["publication_id"]), ("ready", 2))

    def test_an_unchanged_key_is_a_warm_hit_without_revalidation_or_a_new_state(self):
        self.publish(M1)
        c = self.consumer(M1)
        calls, real = [], c._validate
        c._validate = lambda *a: calls.append(1) or real(*a)
        first = c.serve()
        state = c._state
        for _ in range(5):
            self.assertEqual(c.serve(), first)
        self.assertEqual(len(calls), 1)                               # body hashed once
        self.assertIs(c._state, state)                                # warm hits commit nothing
        # A validate-and-commit of the view that is already committed keeps the same tuple, so a concurrent
        # warm hit is not sent back to retry.
        c._hit = lambda *a: False
        c.serve()
        self.assertEqual(len(calls), 2)
        self.assertIs(c._state, state)

    def test_expect_during_a_paused_warm_hit_refuses_the_old_view(self):
        self.publish(M1)
        c = self.consumer(M1)
        self.assertEqual(c.serve()[0], 200)                           # warm
        returned, release = self.gate_first_hit(c)
        t, out = self.late(c)
        self.assertTrue(returned.wait(10))
        c.expect({**expected(M1), "target": {**off.target_of(M1), "as_of_session": "2099-01-01"}})
        release.set()
        t.join(10)
        code, _, st = out["reply"]
        self.assertEqual((code, st["state"]), (503, "stale"))
        self.assertEqual(c.readiness()["state"], "stale")

    def test_statuses_and_expected_pins_are_private_copies(self):
        self.publish(M1)
        exp = expected(M1)
        c = atlas_view.Consumer(self.root, exp)
        exp["target"]["as_of_session"] = "2099-01-01"      # the caller's dict changes after construction
        exp["evidence"]["label"] = "changed"
        st = c.effective_status()
        self.assertEqual(st["state"], "ready")
        st["target"]["as_of_session"] = "tampered"
        st["evidence"]["label"] = "tampered"
        st["state"] = "tampered"
        again = c.effective_status()
        self.assertEqual((again["state"], again["target"]["as_of_session"], again["evidence"]["label"]),
                         ("ready", off.target_of(M1)["as_of_session"], "retrospective"))
        self.assertEqual(c.readiness()["last_session"], off.target_of(M1)["as_of_session"])
        code, body = c.serve()
        self.assertIsInstance(body, bytes)


class MetadataRefusals(Base):
    """Warm and fresh consumers give the same answer for every metadata change; nothing in meta is ignored."""

    def setUp(self):
        super().setUp()
        self.publish(M1)
        self.view = self.root / "views" / off.read_pointer(self.root)["view"]
        self.meta = json.loads((self.view / "meta.json").read_bytes())

    def answer(self, c):
        code, body = c.serve()
        return code, (body["atlas"]["state"], body["atlas"]["detail"]) if code == 503 else len(body)

    def test_warm_and_fresh_agree_on_every_metadata_change(self):
        cases = {
            "conflicting target": ({"target": {**self.meta["target"], "as_of_session": "2099-01-01"}}, "as-of target"),
            "producer": ({"producer": "someone-else/9"}, "producer"),
            "last session": ({"last_session": "2001-01-01"}, "last session"),
            "evidence": ({"evidence": {**self.meta["evidence"], "reconstructed": True}}, "evidence"),
            "pins": ({"pins": {**self.meta["pins"], "warmstart": {"x": 1}}}, "pins do not hash"),
            "target not an object": ({"target": 5}, "malformed"),
            "boolean id": ({"publication_id": True}, "malformed"),
            "evidence not an object": ({"evidence": ["x"]}, "malformed"),
            "digest not hex": ({"inputs_digest": "nothex"}, "malformed"),
        }
        original = (self.view / "meta.json").read_bytes()
        for what, (over, why) in cases.items():
            with self.subTest(what):
                (self.view / "meta.json").write_bytes(original)
                warm = self.consumer(M1)
                self.assertEqual(warm.serve()[0], 200)
                (self.view / "meta.json").write_bytes(off.canonical({**self.meta, **over}))
                w, f = self.answer(warm), self.answer(self.consumer(M1))
                self.assertEqual(w, f)
                self.assertEqual((w[0], w[1][0]), (503, "failed"))
                self.assertIn(why, w[1][1])
                self.assertIsNone(warm.readiness()["publication_id"])
                (self.view / "meta.json").write_bytes(original)
                self.assertEqual(warm.serve()[0], 200)    # and recovers once the metadata is right again

    def test_missing_metadata_is_refused_warm_and_fresh(self):
        warm = self.consumer(M1)
        self.assertEqual(warm.serve()[0], 200)
        (self.view / "meta.json").unlink()
        w, f = self.answer(warm), self.answer(self.consumer(M1))
        self.assertEqual(w, f)
        self.assertEqual(w[1][0], "failed")
        self.assertIn("missing", w[1][1])

    def write_consistent(self, body_pub=None, meta_over=None, pid=2):
        P = json.loads((self.view / "body.json").read_bytes())
        P["publication"].update({"id": pid, **(body_pub or {})})
        body = atlas.encode(P)
        sha = off.sha256_bytes(body)
        meta = {**self.meta, "publication_id": pid, "bytes": len(body), "sha256": sha, **(meta_over or {})}
        name = f"{pid}-{sha[:12]}"
        (self.root / "views" / name).mkdir()
        (self.root / "views" / name / "body.json").write_bytes(body)
        (self.root / "views" / name / "meta.json").write_bytes(off.canonical(meta))
        (self.root / "CURRENT").write_bytes(off.canonical({"publication_id": pid, "view": name, "sha256": sha,
                                                           "bytes": len(body)}))

    def test_a_consistent_view_from_another_producer_is_refused(self):
        self.write_consistent({"producer": "other/1"}, {"producer": "other/1"})
        self.assertEqual(self.answer(self.consumer(M1)), (503, ("failed", "The view was made by another producer")))

    def test_a_consistent_view_with_other_evidence_is_refused(self):
        ev = {**self.meta["evidence"], "label": "something else"}
        self.write_consistent({"evidence": ev}, {"evidence": ev})
        code, (state, detail) = self.answer(self.consumer(M1))
        self.assertEqual((code, state), (503, "failed"))
        self.assertIn("evidence quality", detail)

    def test_a_body_read_error_is_a_refusal_not_an_exception(self):
        body_path = str(self.view / "body.json")
        real = open

        def failing(path, *a, **k):
            if str(path) == body_path:
                raise PermissionError("denied")
            return real(path, *a, **k)
        with mock.patch("builtins.open", failing):
            code, (state, detail) = self.answer(self.consumer(M1))
        self.assertEqual((code, state), (503, "failed"))
        self.assertIn("could not be read", detail)


class UnchangedNeedsAValidView(Base):
    """The producer's "unchanged" shortcut validates the current view in full; otherwise it republishes higher."""

    def corruptions(self):
        def view():
            return self.root / "views" / off.read_pointer(self.root)["view"]

        def truncate():
            b = (view() / "body.json").read_bytes()
            (view() / "body.json").write_bytes(b[:-7])

        def wrong_producer():
            meta = json.loads((view() / "meta.json").read_bytes())
            (view() / "meta.json").write_bytes(off.canonical({**meta, "producer": "other/1"}))
        return {"truncated body": truncate,
                "missing body": lambda: (view() / "body.json").unlink(),
                "invalid metadata": lambda: (view() / "meta.json").write_bytes(b"{nope"),
                "wrong producer": wrong_producer,
                "garbage pointer": lambda: (self.root / "CURRENT").write_bytes(b"garbage")}

    def test_bad_current_view_is_replaced_by_a_higher_publication(self):
        for what, corrupt in self.corruptions().items():
            with self.subTest(what):
                shutil.rmtree(self.root, ignore_errors=True)
                self.publish(M1)
                corrupt()
                self.assertEqual(self.consumer(M1).serve()[0], 503)
                out = self.publish(M1, at=AT + timedelta(minutes=5))
                self.assertEqual((out["outcome"], out["publication_id"]), ("published", 2))
                self.assertNotEqual(out["previous"]["state"], "ready")
                r = self.consumer(M1).readiness()
                self.assertEqual((r["state"], r["publication_id"]), ("ready", 2))
                self.assertEqual(self.publish(M1)["outcome"], "unchanged")   # and is unchanged once valid

    def test_failed_final_swap_over_a_bad_view_then_recovery(self):
        self.publish(M1)
        view = self.root / "views" / off.read_pointer(self.root)["view"]
        (view / "body.json").write_bytes((view / "body.json").read_bytes()[:-3])

        def boom(s):
            if s == "replace_pointer":
                raise OSError("fault at the final swap")
        with self.assertRaises(off.Failed):
            self.publish(M1, fault=boom)
        self.assertEqual(off.read_pointer(self.root)["publication_id"], 1)
        code, body = self.consumer(M1).serve()
        self.assertEqual((code, body["atlas"]["state"]), (503, "failed"))     # the bad view is never served
        out = self.publish(M1)
        self.assertEqual((out["outcome"], out["publication_id"]), ("published", 3))   # 2 was left orphaned
        self.assertEqual(self.consumer(M1).readiness()["publication_id"], 3)


class ReadOnlyConsumer(Base):
    """Inside the consumer: no Atlas kernel, no database, no archive, no file outside the view root, even on failure."""

    def test_no_kernel_call_and_no_read_outside_the_root(self):
        self.publish(M1)
        self.publish(M2)
        opened, watching = [], [False]

        def hook(event, args):
            if watching[0] and event == "open":
                opened.append(str(args[0]))
        sys.addaudithook(hook)
        from market_pulse.intelligence import atlas_inputs, atlas_warmstart
        trap = mock.Mock(side_effect=AssertionError("kernel or input read inside the consumer"))
        patches = [mock.patch.object(atlas, name, trap) for name in ("compute", "prepare", "build", "publish",
                                                                      "code_version", "from_arrays")]
        patches += [mock.patch.object(atlas_warmstart, n, trap) for n in ("load_prefix", "inputs_from", "snapshot",
                                                                          "read_tail", "compose_from", "inputs")]
        patches += [mock.patch.object(atlas_inputs, "from_database", trap)]
        exp1, exp2 = expected(M1), expected(M2)
        threads = threading.active_count()
        for p in patches:
            p.start()
        try:
            watching[0] = True
            for exp in (exp2, exp1, {**exp2, "model_version": "0" * 64}):        # served, refused, refused
                c = atlas_view.Consumer(self.root, exp)
                c.serve(), c.readiness(), c.effective_status()
            c = atlas_view.Consumer(Path(self.tmp.name) / "absent", exp2)
            c.serve(), c.readiness()
            watching[0] = False
        finally:
            watching[0] = False
            for p in patches:
                p.stop()
        trap.assert_not_called()
        self.assertEqual(threading.active_count(), threads)
        base = str(Path(self.tmp.name).resolve())
        self.assertTrue(opened)
        for path in opened:
            self.assertTrue(str(Path(path).resolve()).startswith(base), path)
            self.assertNotRegex(path, r"\.(duckdb|zip)$")

    def test_the_consumer_module_imports_no_kernel_numpy_pandas_or_database(self):
        code = ("import sys; sys.path.insert(0, 'src'); import market_pulse.intelligence.atlas_view; "
                "bad = [m for m in ('numpy', 'pandas', 'duckdb', 'zipfile', 'market_pulse.intelligence.atlas', "
                "'market_pulse.intelligence.atlas_warmstart', 'market_pulse.intelligence.atlas_inputs') "
                "if m in sys.modules]; print(bad)")
        out = subprocess.run([sys.executable, "-I", "-c", code], cwd=ROOT, capture_output=True, text=True, check=True)
        self.assertEqual(out.stdout.strip(), "[]")
        src = (ROOT / "src/market_pulse/intelligence/atlas_view.py").read_text(encoding="utf-8")
        self.assertNotRegex(src, r"\bopen\([^)]*[\"'](w|a|x)")    # never opens anything for writing

    def test_nothing_in_the_app_imports_the_proof(self):
        """Only atlas_route reads the consumer; nothing in the app imports the offline producer."""
        for p in (ROOT / "src").rglob("*.py"):
            if p.name in ("atlas_offline.py", "atlas_view.py"):
                continue
            text = p.read_text(encoding="utf-8")
            self.assertNotRegex(text, r"(?m)^\s*(from|import)\s.*\batlas_offline\b", str(p))
            if p.name != "atlas_route.py":
                self.assertNotRegex(text, r"(?m)^\s*(from|import)\s.*\batlas_view\b", str(p))


class SameSemantics(Base):
    """GET / status / readiness have atlas.Store's shape, plus the publication identity."""

    def test_shapes(self):
        store = atlas.Store(Path(self.tmp.name) / "no-switch.json")
        s_code, s_body = store.serve()
        c = self.consumer(M1)
        c_code, c_body = c.serve()
        self.assertEqual((s_code, c_code), (503, 503))
        self.assertEqual(set(c_body), set(s_body))
        self.assertTrue({"state", "detail", "last_good"} <= set(c_body["atlas"]))
        self.assertTrue(set(store.readiness()) <= set(c.readiness()))
        self.publish(M1)
        code, body = c.serve()
        self.assertEqual(code, 200)
        self.assertIsInstance(body, bytes)
        self.assertEqual(c.effective_status()["state"], "ready")


class Script(unittest.TestCase):
    def run_script(self, *args):
        return subprocess.run([sys.executable, "-B", str(ROOT / "scripts/atlas_offline_proof.py"), *args],
                              capture_output=True, text=True)

    def test_synthetic_invocation_end_to_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = self.run_script("synthetic", "--out", str(Path(tmp) / "v"))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("GET 200", r.stdout)
            self.assertIn("body/readiness identity agree: True", r.stdout)

    def test_guards(self):
        r = self.run_script("synthetic", "--out", str(ROOT / "tmp-view"))
        self.assertEqual(r.returncode, 2)
        self.assertFalse((ROOT / "tmp-view").exists())
        with tempfile.TemporaryDirectory() as tmp:
            live = ROOT / "data" / "database" / "market_pulse.duckdb"
            for cmd in ("fixture", "verify"):
                r = self.run_script(cmd, "--db", str(live), "--through", "2026-12-11", "--manifest-sha256", "0",
                                    "--out", str(Path(tmp) / "v"))
                self.assertEqual(r.returncode, 2, r.stdout)
                self.assertIn("operating database", r.stdout)


if __name__ == "__main__":
    unittest.main()
