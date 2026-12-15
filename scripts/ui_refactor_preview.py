"""Reproducible, isolated preview of the UI refactor next to main (15 Dec 2026). Never touches the live checkout.

It makes two fresh clones at exact commits, each with its own copy of the same database backup, and can start both
offline (no sign-in, no orders) on loopback ports 8768 (candidate) and 8769 (baseline), never 8766 or 8767:

  python scripts/ui_refactor_preview.py --candidate <branch sha> --baseline <main sha> ^
      --backup <a copy of a nightly backup .duckdb> [--atlas <data/atlas copy>] [--bhavcopy <cash_bhavcopy copy>] --start

then, from either clone:

  python scripts/ui_refactor_browser_check.py --base http://127.0.0.1:8768 --compare http://127.0.0.1:8769

Both clones read the same bytes (the receipt records each copy's SHA-256), so numbers and timings compare like for like.
The work folder defaults to a new temporary folder; it must not sit inside the checkout that runs this script.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
SOURCE = "https://github.com/Efrahdev/MarketPulse.git"
PORTS = {"candidate": 8768, "baseline": 8769}


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def git(*args, cwd=None):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def make_clone(name, sha, work, source, backup, atlas, bhavcopy):
    target = work / name
    git("clone", "--quiet", "--no-hardlinks", source, str(target))
    git("checkout", "--quiet", "--detach", sha, cwd=target)
    head = git("rev-parse", "HEAD", cwd=target)
    if not head.startswith(sha) and head != sha:
        raise SystemExit(f"{name}: checked out {head}, expected {sha}")
    db = target / "data" / "database" / "market_pulse.duckdb"
    db.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(backup, db)                          # a copy, never a link: the preview may write to it
    for src, rel in ((atlas, "data/atlas"), (bhavcopy, "data/nse/daily/cash_bhavcopy")):
        if src:
            shutil.copytree(src, target / rel, dirs_exist_ok=True)
    return {"folder": str(target), "commit": head, "port": PORTS[name], "database_sha256": sha256(db)}


def wait_up(port, seconds=240):
    end = time.time() + seconds
    while time.time() < end:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=3) as r:
                if r.status == 200:
                    return True
        except OSError:
            time.sleep(2)
    return False


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--candidate", required=True, help="the branch commit to preview")
    ap.add_argument("--baseline", required=True, help="the main commit to compare against")
    ap.add_argument("--backup", required=True, type=Path, help="a copy of a nightly backup (.duckdb), not the live file")
    ap.add_argument("--atlas", type=Path, help="a copy of data/atlas, for the Atlas warm start")
    ap.add_argument("--bhavcopy", type=Path, help="a copy of data/nse/daily/cash_bhavcopy")
    ap.add_argument("--work", type=Path, help="a new, empty folder for the two clones (default: a temporary folder)")
    ap.add_argument("--source", default=SOURCE, help="where to clone from")
    ap.add_argument("--start", action="store_true", help="start both previews offline and keep them running until Ctrl+C")
    args = ap.parse_args()

    backup = args.backup.resolve()
    if not backup.is_file():
        raise SystemExit(f"No backup file at {backup}")
    if backup == (HERE / "data" / "database" / "market_pulse.duckdb").resolve():
        raise SystemExit("Refused: that is this checkout's own database. Pass a copy of a nightly backup.")
    work = (args.work or Path(tempfile.mkdtemp(prefix="mp-ui-preview-"))).resolve()
    if work == HERE or HERE in work.parents:
        raise SystemExit("Refused: the work folder must sit outside this checkout.")
    work.mkdir(parents=True, exist_ok=True)
    if any(work.iterdir()):
        raise SystemExit(f"Refused: {work} is not empty.")

    receipt = {"source": args.source, "backup_sha256": sha256(backup), "clones": {}}
    for name, sha in (("candidate", args.candidate), ("baseline", args.baseline)):
        receipt["clones"][name] = make_clone(name, sha, work, args.source, backup, args.atlas, args.bhavcopy)
    same = len({c["database_sha256"] for c in receipt["clones"].values()} | {receipt["backup_sha256"]}) == 1
    receipt["same_data"] = same
    (work / "preview.json").write_text(json.dumps(receipt, indent=1), encoding="utf-8")
    print(json.dumps(receipt, indent=1))
    if not same:
        raise SystemExit("The two copies differ from the backup; not comparable.")
    cmd = lambda c: [sys.executable, "-B", "src/market_pulse/session.py", "--offline", "--port", str(c["port"]), "--no-browser"]
    if not args.start:
        for name, c in receipt["clones"].items():
            print(f"{name}: cd {c['folder']} && {' '.join(cmd(c))}")
        return 0
    procs = [subprocess.Popen(cmd(c), cwd=c["folder"]) for c in receipt["clones"].values()]
    try:
        for c in receipt["clones"].values():
            print(f"http://127.0.0.1:{c['port']} {'up' if wait_up(c['port']) else 'NOT UP'} ({c['commit'][:12]})", flush=True)
        print("Run: python scripts/ui_refactor_browser_check.py --base http://127.0.0.1:8768 --compare http://127.0.0.1:8769")
        print("Ctrl+C stops both previews.", flush=True)
        while all(p.poll() is None for p in procs):
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        for p in procs:
            p.terminate()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
