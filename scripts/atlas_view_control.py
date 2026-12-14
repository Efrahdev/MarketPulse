"""Forward Atlas offline view: the reversible, default-off control (draft PR 29, unreleased).

  enable --view-root <folder> --pin <file>   serve /api/rotation/atlas from that validated offline view
  disable                                    switch it off (the routes refuse at once with "switched off")
  status                                     show the control and what the running app would check

It writes only config/atlas_view.local.json (git-ignored, local). Absent means off. It does not start, stop or
contact the app, read a database, compute a map, or write a pin (only the engineering verifier writes pins:
scripts/atlas_offline_proof.py verify --pin-out). Both paths must be absolute and outside the repository.
Rollback: `disable` (or delete the local file). The running app picks the change up on the next request.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def _outside_repo(p: Path) -> bool:
    p = p.resolve()
    return ROOT != p and ROOT not in p.parents


def write(path: Path, cfg: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(cfg, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


def main(argv=None, control=None):
    from market_pulse.intelligence import atlas_route
    control = Path(control) if control else atlas_route.CONTROL
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("enable")
    e.add_argument("--view-root", required=True)
    e.add_argument("--pin", required=True)
    sub.add_parser("disable")
    sub.add_parser("status")
    args = ap.parse_args(argv)
    if args.cmd == "enable":
        root, pin = Path(args.view_root), Path(args.pin)
        if not (root.is_absolute() and pin.is_absolute()):
            print("REFUSED: --view-root and --pin must be absolute paths")
            return 2
        if not (_outside_repo(root) and _outside_repo(pin)):
            print("REFUSED: the view and the pin stay outside the repository")
            return 2
        write(control, {"enabled": True, "view_root": str(root), "pin": str(pin)})
        print("enabled: the Atlas routes now read the offline view (they refuse until a verifier pin for the "
              "current daily gate receipt and source is admitted)")
        return 0
    if args.cmd == "disable":
        write(control, {"enabled": False})
        print("disabled: the Atlas routes refuse with 'switched off'")
        return 0
    enabled, root, pin = atlas_route.read_control(control)
    print(json.dumps({"control_file_present": control.exists(), "enabled": enabled,
                      "view_root_set": bool(root), "pin_set": bool(pin),
                      "view_root_exists": bool(root) and Path(root).is_dir(),
                      "pin_exists": bool(pin) and Path(pin).is_file()}, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
