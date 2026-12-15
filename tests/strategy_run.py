"""One nightly Short-term run on the synthetic fixture with every F&O stock in the F&O ban on every day, shared by
the tests that need it (plan B2 cash eligibility, plan B1 decision journal): the run takes about 30 s, so it runs
once per test process."""
from functools import lru_cache
import json
from pathlib import Path
import tempfile
from unittest import mock


@lru_cache(maxsize=1)
def banned_run():
    """(database, return code, served snapshot dict, pipeline_state folder)."""
    import rotation_fixture as F
    from market_pulse.nse import pipeline, settings as S, strategy
    tmp = tempfile.TemporaryDirectory()
    state = Path(tmp.name)
    real_path = S.path
    db = F.database(count=60)
    pipeline.init(db)
    db.execute("""INSERT INTO ref.instrument (symbol, is_fno, is_nifty500, excluded, tv_sector, tv_industry)
                  SELECT symbol, bool_or(symbol IN (SELECT symbol FROM clean.fno_stock_1d)), true, false,
                         'Information Technology', 'IT - Software'
                  FROM clean.stock_eod_1d GROUP BY symbol""")
    db.execute("UPDATE clean.fno_stock_1d SET in_ban = true")
    with mock.patch.object(S, "path", lambda key: state / key if key == "pipeline_state" else real_path(key)):
        rc = strategy.run(db)
    folder = state / "pipeline_state"
    snap = json.loads((folder / "strategy_latest.json").read_text(encoding="utf-8"))
    banned_run.keep = tmp          # the folder lives as long as the process
    return db, rc, snap, folder
