"""Reproduce the 229-session baseline, then replay explicit corporate actions.

Run only inside .worktrees/quant. Reuses the existing raw report tree and
NSE loaders. All imported tables live in a disposable in-memory connection;
no operating/frozen database or production configuration is opened for write.
"""
from collections import Counter
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
import argparse
import json
from pathlib import Path
import subprocess
import time
from unittest.mock import patch

import duckdb
import numpy as np

from market_pulse.nse import settings as NS, load_raw, build_clean
from market_pulse.intelligence import (
    availability, compute, membership_history, validated_returns as V,
    sector_regime as K, sector_replay as replay,
)
from market_pulse.intelligence.corporate_actions import Registry
from market_pulse.intelligence.settings import model, fingerprint

QUANT = Path(__file__).resolve().parents[1]
ROOT = QUANT.parents[1]
BASE_HEAD = "345f99b22e269518be788dfdeb6b12ae16d07879"
BASE_RETURN = "bc25b7fd45245974bec24ef5d4166274f67e832ec0eb7702385ad6137b6902c4"
BUDGET = date(2026, 2, 1)
THROUGH = date(2026, 12, 7)
FILES = {"config/quant_corporate_actions_2026_research.json",
         "src/market_pulse/intelligence/corporate_actions.py",
         "src/market_pulse/intelligence/return_continuity.py",
         "src/market_pulse/intelligence/validated_returns.py",
         "src/market_pulse/intelligence/quality.py",
         "src/market_pulse/intelligence/sector_replay.py",
         "tests/test_quant_corporate_actions.py",
         "scripts/quant_replay_corporate_actions.py",
         "docs/quant_03H_03J.md"}


def git(*args, cwd=QUANT):
    return subprocess.check_output(["git", *args], cwd=cwd, text=True).strip()


def check_workspace():
    if QUANT.name != "quant" or QUANT.parent.name != ".worktrees" or Path.cwd().resolve() != QUANT:
        raise RuntimeError("Run inside the existing .worktrees/quant worktree")
    if git("rev-parse", "HEAD") != BASE_HEAD:
        raise RuntimeError("Unexpected Quant base HEAD")
    changes = subprocess.check_output(["git", "status", "--porcelain", "--untracked-files=all"],cwd=QUANT,text=True)
    unexpected = [line for line in changes.splitlines() if line[3:].replace('\\','/') not in FILES]
    if unexpected:
        raise RuntimeError("Unrelated worktree changes: " + str(unexpected))


def compare_arrays(old, new, register):
    # The new adapter is not permitted to mutate the original observations.
    np.testing.assert_array_equal(old.official_exchange,new.official_exchange)
    np.testing.assert_array_equal(old.official_session,new.official_session)
    np.testing.assert_array_equal(old.endpoints,new.endpoints)
    if (old.symbols,old.sessions,old.exchange_sessions)!=(new.symbols,new.sessions,new.exchange_sessions):
        raise RuntimeError("Return axis changed")
    for name, old_index in old.index_analytical.items():
        np.testing.assert_array_equal(old_index,new.index_analytical[name])
    event = np.zeros(old.accepted_exchange.shape,bool)
    rows={d:i for i,d in enumerate(old.exchange_sessions)}
    cols={s:i for i,s in enumerate(old.symbols)}
    for e in register.events:
        if e.ex_date in rows and e.symbol in cols:
            event[rows[e.ex_date],cols[e.symbol]]=True
    common = np.isfinite(old.accepted_exchange)&np.isfinite(new.accepted_exchange)&~event
    np.testing.assert_allclose(old.accepted_exchange[common],new.accepted_exchange[common],rtol=0,atol=0)
    print("Common non-event exchange returns unchanged:",int(common.sum()),flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    a=parser.parse_args()
    check_workspace()
    recovery=(ROOT/".worktrees/recovery").resolve()
    if a.output.resolve().parent != recovery or a.output.exists() or a.output.suffix.lower() != ".json":
        raise ValueError("New JSON report must be in the existing recovery directory")
    saved=json.loads(a.baseline.read_text(encoding="utf-8"))
    identity=saved["identity"]
    if identity["return_fingerprint"] != BASE_RETURN:
        raise ValueError("Wrong extended baseline report")
    settings=model()
    if fingerprint(settings)!=identity["settings_fingerprint"]:
        raise ValueError("Research model settings changed")
    params=K.Parameters(**identity["params"])
    if params.benchmark_coverage != 1.0:
        raise ValueError("Strict benchmark coverage required")
    register=Registry.load(QUANT/"config/quant_corporate_actions_2026_research.json")
    production_before=git("rev-parse","HEAD",cwd=ROOT)
    cfg=json.loads((ROOT/"config/nse_pipeline.json").read_text(encoding="utf-8"))
    cfg["history_start"]="2026-01-01"
    expected={date.fromisoformat(s) for s in identity["sessions"]}
    if len(expected)!=229 or BUDGET not in expected:
        raise ValueError("Unexpected saved analytical calendar")
    special={date.fromisoformat(d) for d in cfg["muhurat_days"] if min(expected)<=date.fromisoformat(d)<=THROUGH}
    exchange_expected=expected|special
    if len(exchange_expected)!=230:
        raise ValueError("Unexpected saved exchange calendar")
    original_regular=availability.regular_day
    began=time.perf_counter()
    print("=== STRICT CORPORATE ACTION REPLAY ===",flush=True)
    print("Registry:",register.fingerprint,"| coverage:",register.coverage,"| events:",len(register.events),flush=True)
    with patch.object(NS,"ROOT",ROOT), patch.object(NS,"settings",lambda:cfg), \
         patch.object(availability,"regular_day",lambda d:d==BUDGET or original_regular(d)), \
         duckdb.connect(":memory:",config={"temp_directory":""}) as conn:
        conn.execute(NS.path("schema_sql").read_text(encoding="utf-8"))
        required={"cash_bhavcopy","delivery","index_close"}
        loaded=load_raw.load_all(conn,only=required,before=THROUGH+timedelta(days=1))
        if set(loaded)!=required or any(x["failed"] for x in loaded.values()):
            raise RuntimeError("Raw import failed")
        for table,column in (("raw.cash_bhavcopy_1d","trad_dt"),("raw.delivery_1d","date1"),("raw.index_close_1d","index_date")):
            actual={r[0] for r in conn.execute(f"SELECT DISTINCT {column} FROM {table}").fetchall()}
            if actual!=exchange_expected:
                raise RuntimeError(f"Calendar mismatch {table}: missing={sorted(exchange_expected-actual)} extra={sorted(actual-exchange_expected)}")
        build_clean.build_ref(conn)
        build_clean.build_clean(conn)
        assumed=membership_history.runtime_observation(lambda:datetime.now(timezone.utc))
        inputs=compute.load_inputs(conn,THROUGH,reference_mode="temporal",assumed_reference=assumed)
        legacy=V.load_research(conn,inputs.panel,allow_unverified_history=True)
        if legacy.fingerprint!=BASE_RETURN:
            raise RuntimeError("Legacy fingerprint changed: "+legacy.fingerprint)
        e0,_,g0=replay.align(inputs,legacy,settings)
        np.testing.assert_array_equal(e0,identity["eligible"])
        np.testing.assert_array_equal(g0.matrix,identity["membership"])
        if tuple(g0.ids)!=tuple(identity["sector_ids"]) or tuple(legacy.symbols)!=tuple(identity["symbols"]):
            raise ValueError("Reference axes changed")
        base=K.compute(legacy.analytical,e0,g0.matrix,params=params)
        for key,value in base.items():
            old=saved["output"][key]
            if value.dtype.kind in "USb": np.testing.assert_array_equal(value,old)
            else: np.testing.assert_allclose(value,np.asarray(old,dtype=float),rtol=1e-10,atol=1e-12,equal_nan=True)
        print("Legacy extended baseline reproduced: PASSED",flush=True)
        new=V.load_research(conn,inputs.panel,allow_unverified_history=True,corporate_actions=register)
        compare_arrays(legacy,new,register)
        print("\n=== REGISTERED EVENT AUDIT ===",flush=True)
        rows={d:i for i,d in enumerate(new.exchange_sessions)}; cols={s:i for i,s in enumerate(new.symbols)}
        events=[]
        for event in register.events:
            if event.ex_date not in rows or event.symbol not in cols:
                raise RuntimeError(f"Registered event absent from full replay: {event.symbol} {event.ex_date}")
            t,j=rows[event.ex_date],cols[event.symbol]
            details=dict(asdict(event),factor=event.factor,
                         official_return=new.official_exchange[t,j],old_accepted_return=legacy.accepted_exchange[t,j],
                         corrected_return=new.accepted_exchange[t,j],reason=new.exchange_reason[t,j],
                         next_exchange_return=new.accepted_exchange[t+1,j] if t+1<len(new.exchange_sessions) else None)
            if event.kind=="share_count" and not str(details["reason"]).startswith("confirmed_adjustment_"):
                print("UNRESOLVED REGISTERED ADJUSTMENT:",event.symbol,event.ex_date,details["reason"],flush=True)
            print(json.dumps(replay._jsonable(details),allow_nan=False),flush=True)
            events.append(details)
        print("\n=== FULL INDEPENDENT SCALAR AND PREFIX VERIFICATION ===",flush=True)
        result=replay.report(inputs,new,settings,params)
        e1,_,g1=replay.align(inputs,new,settings)
        np.testing.assert_array_equal(g1.matrix,g0.matrix)
        prior=np.zeros_like(e1); prior[1:]=e1[:-1]
        rejected=[]
        for t,j in np.argwhere(prior&~np.isfinite(new.analytical)):
            lo,hi=new.endpoints[t-1]+1,new.endpoints[t]+1
            rejected.append(dict(session=new.sessions[t],symbol=new.symbols[j],
                                 interval_reasons=new.exchange_reason[lo:hi,j].tolist(),
                                 official_returns=new.official_exchange[lo:hi,j].tolist()))
        result["corporate_action_validation"]=replay._jsonable(dict(
            registry_sha256=register.fingerprint, registry_coverage=register.coverage,
            legacy_fingerprint=legacy.fingerprint, event_audit=events, eligible_rejected_intervals=rejected,
            legacy_exchange_accepted=int(np.isfinite(legacy.accepted_exchange).sum()),
            new_exchange_accepted=int(np.isfinite(new.accepted_exchange).sum()),
            eligibility_added=int((e1&~e0).sum()), eligibility_removed=int((e0&~e1).sum()),
            strict_coverage=params.benchmark_coverage,
            warnings=["Partial retrospective event coverage, not point-in-time validation.",
                      "Structural anchor validity is not independent source corroboration.",
                      "VEDL demerger return deliberately unavailable; no factor inferred.",
                      "Nominal price histories required; no adjustment to raw storage."]))
        print(json.dumps(result["summary"],indent=2,allow_nan=False),flush=True)
        print("\n=== REMAINING ELIGIBLE RETURN REJECTIONS ===",flush=True)
        for r in rejected: print(json.dumps(replay._jsonable(r),allow_nan=False),flush=True)
        print("\n=== LATEST STRICT REGIMES ===",flush=True)
        for j,name in enumerate(g1.ids):
            o=result["output"]
            print(name, "strength20:",o["strength_20"][-1][j],"acceleration:",o["acceleration_scaled"][-1][j],
                  "breadth5:",o["breadth_5"][-1][j],"regime:",o["regime"][-1][j],
                  "confirmation:",o["breadth_confirmation"][-1][j],flush=True)
        with a.output.open("x",encoding="utf-8") as f:
            json.dump(result,f,indent=2,allow_nan=False)
    print("\n=== FINAL RESULT ===",flush=True)
    print("Registry fingerprint:",register.fingerprint)
    print("Corrected return fingerprint:",new.fingerprint)
    print("Replay fingerprint:",result["replay_fingerprint"])
    print("Eligibility added:",int((e1&~e0).sum()),"removed:",int((e0&~e1).sum()))
    print("Remaining eligible rejected intervals:",len(rejected))
    print("Audit report:",a.output)
    print("Production HEAD before:",production_before)
    print("Production HEAD after:",git("rev-parse","HEAD",cwd=ROOT))
    print("No persistent database opened; temporary connection closed.")
    print("Historical verification completed; research acceptance remains a separate decision.")
    print("Total seconds:",round(time.perf_counter()-began,3))


if __name__=="__main__":
    main()
