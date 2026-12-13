"""Freeze the Forward Atlas warm-start manifest from the local cash bhavcopy archive (reads ZIPs; writes one file).

Lists every archive session before the boundary (default: history_start in config/nse_pipeline.json) with its file
name and SHA-256, plus a few overlap sessions from the boundary for the join check. A session with two files (a
corrected copy) is refused: keep one, then freeze. The manifest is a private sidecar: it is written under data/
(git-ignored) or outside the repository, never into tracked files.

  .\\.venv\\Scripts\\python.exe -B scripts\\atlas_warmstart_manifest.py
  .\\.venv\\Scripts\\python.exe -B scripts\\atlas_warmstart_manifest.py --zips D:\\archive\\cash_bhavcopy --overlap 5
"""
from __future__ import annotations

import argparse
from datetime import date
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse.intelligence import atlas_warmstart as ws  # noqa: E402


def main(argv=None):
    from market_pulse.nse import settings as S
    cfg = ws.config() or {}
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--zips", type=Path, default=cfg.get("zip_dir"))
    ap.add_argument("--boundary", default=S.settings()["history_start"])
    ap.add_argument("--overlap", type=int, default=5)
    ap.add_argument("--out", type=Path, default=cfg.get("manifest"))
    args = ap.parse_args(argv)
    if args.zips is None or args.out is None:
        ap.error("--zips and --out are needed when config/atlas.json has no warmstart block")
    out = args.out.resolve()
    if ROOT in out.parents and (ROOT / "data") not in out.parents:
        print(f"REFUSED: {out.name} would be inside tracked repository files; use data/ or a private folder")
        return 2
    man = ws.make_manifest(args.zips, date.fromisoformat(args.boundary), args.overlap)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(out.suffix + ".tmp")
    tmp.write_text(json.dumps(man, indent=1), encoding="utf-8")
    os.replace(tmp, out)
    print(f"Froze {len(man['prefix'])} sessions {man['prefix'][0]['session']}..{man['prefix'][-1]['session']} "
          f"and {len(man['overlap'])} overlap sessions from {man['boundary']} into {out.name}; "
          f"sha256 {ws.sha256(out)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
