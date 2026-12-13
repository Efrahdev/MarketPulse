"""Forward Atlas warm-start: frozen archive prefix, verification, boundary checks and the join (atlas_warmstart.py).

Synthetic NSE-format ZIPs in a temporary folder only (made-up prices; no real archive, database or oracle).
The archive checks need numpy and pandas; the join needs the app's DuckDB package (skipped without it).
  python -m unittest tests.test_atlas_warmstart
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from market_pulse.intelligence import atlas, atlas_warmstart as ws  # noqa: E402
from market_pulse.nse.load_raw import UDIFF  # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))


def weekdays(start: date, count: int):
    out, d = [], start
    while len(out) < count:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def prices(T, N, seed=3):
    rng = np.random.default_rng(seed)
    ret = rng.normal(0.0004, 0.015, (T, N))
    start = rng.uniform(100, 2000, N)
    close = np.round(start * np.cumprod(1 + ret, axis=0), 2)
    prev = np.vstack([np.round(start, 2), close[:-1]])
    open_ = np.round(prev * (1 + rng.normal(0, 0.003, (T, N))), 2)
    high = np.round(np.maximum(open_, close) * 1.004, 2)
    low = np.round(np.minimum(open_, close) * 0.996, 2)
    volume = np.round(rng.lognormal(np.log(1.5e6), 0.3, (T, N)))
    return {"o": open_, "h": high, "l": low, "c": close, "pc": prev, "v": volume,
            "t": np.round(volume * close, 2), "n": volume // 50}


def zip_name(d: date, corrected=False):
    return f"BhavCopy_NSE_CM_0_0_0_{d:%Y%m%d}_F_0000{'_corrected' if corrected else ''}.csv.zip"


def write_zip(folder: Path, d: date, symbols, px, t, extra=(), corrected=False, tweak=None):
    """One UDiFF cash bhavcopy in NSE's layout (header row, positional columns)."""
    lines = [",".join(x.upper() for x in UDIFF)]
    rows = [(j, s, "EQ") for j, s in enumerate(symbols)] + list(extra)
    for j, s, series in rows:
        f = {c: "" for c in UDIFF}
        f.update(trad_dt=d.isoformat(), biz_dt=d.isoformat(), sgmt="CM", src="NSE", fin_instrm_tp="STK",
                 fin_instrm_id=str(1000 + j + (50_000 if series != "EQ" else 0)), isin=f"INE{j:09d}",
                 tckr_symb=s, scty_srs=series, fin_instrm_nm=s,
                 opn_pric=repr(float(px["o"][t, j])), hgh_pric=repr(float(px["h"][t, j])),
                 lw_pric=repr(float(px["l"][t, j])), cls_pric=repr(float(px["c"][t, j])),
                 last_pric=repr(float(px["c"][t, j])), prvs_clsg_pric=repr(float(px["pc"][t, j])),
                 ttl_tradg_vol=str(int(px["v"][t, j])), ttl_trf_val=repr(float(px["t"][t, j])),
                 ttl_nb_of_txs_exctd=str(int(px["n"][t, j])), ssn_id="F1", new_brd_lot_qty="1")
        if series != "EQ":
            f["cls_pric"] = "1.0"
        if tweak:
            tweak(f)
        lines.append(",".join(f[c] for c in UDIFF))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(zip_name(d, corrected).replace(".zip", ""), "\n".join(lines) + "\n")
    path = folder / zip_name(d, corrected)
    path.write_bytes(buf.getvalue())
    return path


class Archive:
    """A temporary archive: `days` sessions of `symbols`, the first `split` of them before the boundary."""

    def __init__(self, tmp, days, symbols, px, split, overlap=2):
        self.dir = Path(tmp) / "cash_bhavcopy"
        self.dir.mkdir()
        self.days, self.symbols, self.px, self.split = days, symbols, px, split
        for t, d in enumerate(days):
            extra = [(0, symbols[0], "BE"), (1, symbols[1], "GB")] if t == 0 else ()
            write_zip(self.dir, d, symbols, px, t, extra)
        self.boundary = days[split]
        self.manifest = Path(tmp) / "manifest.json"
        self.freeze(overlap)

    def freeze(self, overlap=2):
        self.manifest.write_text(json.dumps(ws.make_manifest(self.dir, self.boundary, overlap)))

    def load(self):
        return ws.load_prefix(self.manifest, self.dir, muhurat=set())


class ArchivePrefix(unittest.TestCase):
    def setUp(self):
        ws._CACHE.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.days = weekdays(date(2026, 1, 1), 12)
        self.symbols = ["AAA", "BBB", "CCC", "DDD"]
        self.px = prices(len(self.days), len(self.symbols))
        self.a = Archive(self.tmp.name, self.days, self.symbols, self.px, split=8)

    def tearDown(self):
        self.tmp.cleanup()

    def test_prefix_rows_follow_the_app_loader(self):
        pre = self.a.load()
        self.assertEqual(pre.sessions, tuple(self.days[:8]))
        self.assertEqual(sorted(pre.overlap), self.days[8:10])
        self.assertEqual(len(pre.rows), 8 * 4)                     # BE duplicate dropped (EQ first), GB ignored
        first = pre.rows[pre.rows["trade_date"] == self.days[0]].set_index("symbol")
        self.assertEqual(first.at["AAA", "series"], "EQ")
        self.assertEqual(first.at["AAA", "close"], float(self.px["c"][0, 0]))   # exact, not re-rounded
        self.assertEqual(int(first.at["BBB", "volume"]), int(self.px["v"][0, 1]))
        self.assertIn("reconstructed, not dated observations", pre.stamp)
        self.assertIs(self.a.load(), pre)                          # cached while files and manifest are unchanged

    def test_muhurat_session_is_kept_out_of_analysis(self):
        pre = ws.load_prefix(self.a.manifest, self.a.dir, muhurat={self.days[3]})
        self.assertNotIn(self.days[3], pre.sessions)
        self.assertIn((self.days[3], "muhurat", False), pre.calendar)

    def assertUnavailable(self, fragment):
        ws._CACHE.clear()
        with self.assertRaises(ws.Unavailable) as cm:
            self.a.load()
        self.assertIn(fragment, str(cm.exception))

    def test_missing_manifest(self):
        self.a.manifest.unlink()
        self.assertUnavailable("manifest not found")

    def test_malformed_manifest(self):
        self.a.manifest.write_text('{"contract": "MarketPulse.atlas-warmstart/1", "boundary": "x", "prefix": []}')
        self.assertUnavailable("malformed")

    def test_missing_archive_file(self):
        (self.a.dir / zip_name(self.days[2])).unlink()
        self.assertUnavailable("is missing")

    def test_revised_archive_file(self):
        write_zip(self.a.dir, self.days[2], self.symbols, self.px, 2, corrected=True)
        self.assertUnavailable("Revised archive")

    def test_changed_bytes(self):
        path = self.a.dir / zip_name(self.days[2])
        write_zip(self.a.dir, self.days[2], self.symbols, self.px, 2,
                  tweak=lambda f: f.__setitem__("cls_pric", "999.0") if f["tckr_symb"] == "CCC" else None)
        os.utime(path, ns=(1, 1))
        self.assertUnavailable("has changed since it was frozen")

    def test_archive_session_left_out_of_the_manifest(self):
        man = json.loads(self.a.manifest.read_text())
        man["prefix"] = man["prefix"][:3] + man["prefix"][4:]
        self.a.manifest.write_text(json.dumps(man))
        self.assertUnavailable("is not in the frozen manifest")

    def test_inside_date_must_match(self):
        write_zip(self.a.dir, self.days[2], self.symbols, self.px, 2,
                  tweak=lambda f: f.update(trad_dt=self.days[1].isoformat()))
        self.a.freeze()
        self.assertUnavailable("the date inside the file")

    def test_two_files_for_one_session_cannot_be_frozen(self):
        write_zip(self.a.dir, self.days[2], self.symbols, self.px, 2, corrected=True)
        with self.assertRaises(ws.Unavailable):
            self.a.freeze()


class BoundaryChecks(unittest.TestCase):
    def setUp(self):
        ws._CACHE.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.days = weekdays(date(2026, 1, 1), 12)
        self.symbols = ["AAA", "BBB", "TECHM", "DDD"]
        self.px = prices(len(self.days), len(self.symbols))
        self.a = Archive(self.tmp.name, self.days, self.symbols, self.px, split=8)
        self.pre = self.a.load()

    def tearDown(self):
        self.tmp.cleanup()

    def tail(self, d):
        return self.pre.overlap[d].copy()        # the database rows for d, as the app's loader stored them

    def test_overlap_matches_row_for_row(self):
        d = self.days[8]
        self.assertEqual(ws.check_overlap(d, self.pre.overlap[d], self.tail(d)), 4)

    def test_corrected_overlap_value_is_refused(self):
        d = self.days[8]
        t = self.tail(d)
        t.loc[t["symbol"] == "BBB", "close"] += 0.05
        with self.assertRaisesRegex(ws.Unavailable, "BBB.close"):
            ws.check_overlap(d, self.pre.overlap[d], t)
        with self.assertRaisesRegex(ws.Unavailable, "database-only"):
            extra = t.iloc[:1].copy()
            extra["symbol"] = "NEWCO"
            import pandas as pd
            ws.check_overlap(d, self.pre.overlap[d], pd.concat([self.tail(d), extra]))

    def test_continuity_across_the_boundary(self):
        last = self.pre.rows[self.pre.rows["trade_date"] == self.days[7]]
        first = self.tail(self.days[8])
        self.assertEqual(ws.check_continuity(last, first, self.days[8], []), (4, 0))

    def test_split_on_the_boundary_needs_a_registered_action(self):
        last = self.pre.rows[self.pre.rows["trade_date"] == self.days[7]]
        first = self.tail(self.days[8])
        first.loc[first["symbol"] == "TECHM", ["prev_close", "close"]] /= 2     # 1:2 adjustment reported on B
        with self.assertRaisesRegex(ws.Unavailable, "TECHM"):
            ws.check_continuity(last, first, self.days[8], [])
        with self.assertRaisesRegex(ws.Unavailable, "TECHM"):                    # registered on another day
            ws.check_continuity(last, first, self.days[8], [("TECHM", self.days[9])])
        self.assertEqual(ws.check_continuity(last, first, self.days[8], [("TECHM", self.days[8])]), (4, 1))


def synthetic(T, N=48, seed=7):
    rng = np.random.default_rng(seed)
    days = weekdays(date(2026, 1, 1), T)
    sec_idx = np.arange(N) % 4
    ind_idx = (np.arange(N) // 4) % 2 + 2 * sec_idx
    market = rng.normal(0.0004, 0.011, T)
    sector = rng.normal(0, 0.007, (T, 4))
    ret = market[:, None] + sector[:, sec_idx] + rng.normal(0, 0.013, (T, N))
    eligible = np.ones((T, N), bool)
    eligible[:5] = False
    sectors = [f"sector:s{g}" for g in range(4)]
    return atlas.from_arrays(days, [f"S{j:02d}" for j in range(N)], ret, eligible,
                             np.broadcast_to(sec_idx, (T, N)), sectors, np.broadcast_to(ind_idx, (T, N)),
                             [f"industry:i{g}" for g in range(8)], ["assumed"] * T, source="synthetic")


class EmptyMapGuard(unittest.TestCase):
    """The same kernels on a 69-session history leave every gate unknown; the producer refuses to publish it."""

    def test_short_history_is_refused_and_full_history_publishes(self):
        store = atlas.Store()
        at = datetime(2026, 12, 13, 22, tzinfo=IST)
        whole = synthetic(233)
        cut = lambda a: np.asarray(a)[-69:]
        short = atlas.MathInputs(whole.sessions[-69:], whole.symbols, cut(whole.returns), cut(whole.eligible),
                                 cut(whole.sector), cut(whole.industry), whole.provenance[-69:], whole.sector_names,
                                 "synthetic tail", "short")
        with self.assertRaisesRegex(atlas.EmptyMap, "69 sessions of history"):
            atlas.publish(short, published_at=at, store=store)
        self.assertIsNone(store.current)
        meta = atlas.publish(whole, published_at=at, store=store)
        self.assertGreater(atlas.check_not_empty(json.loads(store.current[1])), 0)
        self.assertEqual(meta["source_fingerprint"], whole.fingerprint)


try:
    import duckdb  # noqa: F401
    HAVE_DB = True
except ImportError:
    HAVE_DB = False


@unittest.skipUnless(HAVE_DB, "needs the app's DuckDB package")
class Join(unittest.TestCase):
    """The real tracked universe with made-up prices over 233 sessions: the first 164 as archive ZIPs, the last 69
    in a database. The warm-started inputs must equal the inputs of one database holding all 233 sessions."""

    PREFIX, TAIL = 164, 69

    @classmethod
    def setUpClass(cls):
        from market_pulse.intelligence import availability, reference
        from market_pulse.nse import settings as nse_settings
        cls.tmp = tempfile.TemporaryDirectory()
        end = date(2026, 12, 11)
        days = [end]
        while len(days) < cls.PREFIX + cls.TAIL:
            days.append(availability.previous_session(days[-1]))
        cls.days = days[::-1]
        cls.symbols = list(reference.configured_universe())
        cls.px = prices(len(cls.days), len(cls.symbols), seed=11)
        cls.archive = Archive(cls.tmp.name, cls.days, cls.symbols, cls.px, split=cls.PREFIX, overlap=3)
        cls.cfg = {"manifest": cls.archive.manifest, "zip_dir": cls.archive.dir}
        cls.boundary = cls.days[cls.PREFIX]
        cls.end = end

        from market_pulse.intelligence.corporate_actions import VERSION
        cls.register = Path(cls.tmp.name) / "register.json"     # no actions: the made-up prices have none
        cls.register.write_text(json.dumps({"version": VERSION, "coverage": "partial_unverified_vintage",
                                            "events": []}))

        def database(first):
            import pandas as pd
            db = duckdb.connect(":memory:")
            db.execute(nse_settings.path("schema_sql").read_text(encoding="utf-8"))
            ts = range(first, len(cls.days))
            db.executemany("INSERT INTO ref.trading_day (trade_date, session_type, use_in_analysis) "
                           "VALUES (?, 'regular', TRUE)", [[cls.days[t]] for t in ts])
            N = len(cls.symbols)
            pick = lambda k, cast=float: np.concatenate([cls.px[k][t] for t in ts]).astype(cast)
            frame = pd.DataFrame({
                "trade_date": [cls.days[t] for t in ts for _ in range(N)], "symbol": cls.symbols * len(ts),
                "series": "EQ", "open": pick("o"), "high": pick("h"), "low": pick("l"), "close": pick("c"),
                "last": pick("c"), "prev_close": pick("pc"), "volume": pick("v", np.int64),
                "turnover_rs": pick("t"), "trades": pick("n", np.int64)})
            db.register("_f", frame)
            db.execute("""INSERT INTO clean.stock_eod_1d (trade_date, symbol, series, open, high, low, close, last,
                          prev_close, volume, turnover_rs, trades)
                          SELECT trade_date, symbol, series, open, high, low, close, last, prev_close, volume,
                                 turnover_rs, trades FROM _f""")
            db.unregister("_f")
            return db

        cls.database = staticmethod(database)
        cls.tail_db = database(cls.PREFIX)
        cls.whole_db = database(0)
        from market_pulse.intelligence import membership_history
        cls.assumed = membership_history.runtime_observation(lambda: datetime(2026, 12, 13, 22, tzinfo=IST))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def combined(self, db=None):
        ws._CACHE.clear()
        return ws.inputs(db or self.tail_db, self.end, assumed=self.assumed, cfg=self.cfg, register=self.register)

    def test_combined_equals_one_full_database(self):
        from market_pulse.intelligence import atlas_inputs
        m, report = self.combined()
        whole = atlas_inputs.from_database(self.whole_db, self.end, assumed=self.assumed, register=self.register)
        self.assertEqual(len(m.sessions), self.PREFIX + self.TAIL)
        self.assertEqual(m.sessions, whole.sessions)
        self.assertEqual(m.symbols, whole.symbols)
        np.testing.assert_array_equal(m.returns, whole.returns)
        np.testing.assert_array_equal(m.eligible, whole.eligible)
        np.testing.assert_array_equal(m.sector, whole.sector)
        self.assertEqual(m.provenance, whole.provenance)
        self.assertEqual((report["prefix_sessions"], report["tail_sessions"]), (self.PREFIX, self.TAIL))
        self.assertEqual(report["overlap_rows"], 3 * len(self.symbols))
        self.assertIn("warm-start 164 archive sessions", m.source)
        self.assertTrue(m.fingerprint.endswith(":ws" + report["manifest_sha256"][:16]))

    def test_split_hand_over_equals_inputs_without_touching_the_live_database_later(self):
        """The publisher's two halves: snapshot on the engine's reader, then inputs_from with that reader closed."""
        m, report = self.combined()
        db = self.database(self.PREFIX)
        ws._CACHE.clear()
        ev = ws.snapshot(db, self.end, assumed=self.assumed, cfg=self.cfg, register=self.register)
        db.close()                                           # the background half must not need it
        pauses = []
        m2, report2 = ws.inputs_from(ev, pause=lambda: pauses.append(1))
        self.assertGreater(len(pauses), self.PREFIX)         # one per archive file, plus the joins
        self.assertEqual((m2.sessions, m2.symbols, m2.provenance, m2.fingerprint, m2.source),
                         (m.sessions, m.symbols, m.provenance, m.fingerprint, m.source))
        np.testing.assert_array_equal(m2.returns, m.returns)
        np.testing.assert_array_equal(m2.eligible, m.eligible)
        np.testing.assert_array_equal(m2.sector, m.sector)
        np.testing.assert_array_equal(m2.industry, m.industry)
        self.assertEqual(report2, report)

    def test_manifest_changed_between_the_halves_is_refused(self):
        db = self.database(self.PREFIX)
        ev = ws.snapshot(db, self.end, assumed=self.assumed, cfg=self.cfg, register=self.register)
        from dataclasses import replace
        with self.assertRaisesRegex(ws.Unavailable, "manifest changed during the build"):
            ws.inputs_from(replace(ev, manifest_sha256="0" * 64))

    def test_database_alone_is_refused_and_combined_publishes(self):
        from market_pulse.intelligence import atlas_inputs
        at = datetime(2026, 12, 13, 22, tzinfo=IST)
        alone = atlas_inputs.from_database(self.tail_db, self.end, assumed=self.assumed, register=self.register)
        self.assertEqual(len(alone.sessions), self.TAIL)
        with self.assertRaises(atlas.EmptyMap):
            atlas.publish(alone, published_at=at, store=atlas.Store())
        m, _ = self.combined()
        store = atlas.Store()
        atlas.publish(m, published_at=at, store=store)
        self.assertGreater(atlas.check_not_empty(json.loads(store.current[1])), 0)

    def test_corrected_tail_changes_the_fingerprint(self):
        m, _ = self.combined()
        db = self.database(self.PREFIX)
        sym = self.symbols[0]
        db.execute("UPDATE clean.stock_eod_1d SET close = close * 1.01 WHERE symbol = ? AND trade_date = ?",
                   [sym, self.days[-2]])
        m2, _ = self.combined(db)
        self.assertNotEqual(m.fingerprint, m2.fingerprint)

    def test_unavailable_warm_start_fails_clearly(self):
        cfg = {"manifest": Path(self.tmp.name) / "absent.json", "zip_dir": self.archive.dir}
        with self.assertRaisesRegex(ws.Unavailable, "manifest not found"):
            ws.inputs(self.tail_db, self.end, assumed=self.assumed, cfg=cfg, register=self.register)

    def test_database_that_does_not_start_at_the_boundary_is_refused(self):
        db = self.database(self.PREFIX + 1)
        with self.assertRaisesRegex(ws.Unavailable, "history starts on"):
            self.combined(db)
        db = self.database(self.PREFIX - 1)
        with self.assertRaisesRegex(ws.Unavailable, "already holds sessions before"):
            self.combined(db)


if __name__ == "__main__":
    unittest.main()
