"""Which Market Pulse is answering on the port, and is it the code that is on disk now?

Used by Start_Market_Pulse.cmd when port 8766 is already taken. It only reads: it asks the
running server for /api/build and hashes src/market_pulse the same way the server did when
it started. It never stops or changes the running process.

Exit codes: 0 = running build matches the files on disk, 2 = a different (usually older)
build is running, 3 = something on the port does not answer as Market Pulse.
"""
import json
from pathlib import Path
import sys
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse.perf import source_build  # noqa: E402  (stdlib only, no database)


def main(port=8766):
    disk = source_build()
    try:
        with urlopen(f"http://127.0.0.1:{port}/api/build", timeout=5) as response:
            running = json.loads(response.read())
    except HTTPError as exc:
        if exc.code == 404:
            print("The Market Pulse running now was started before build checks existed, so it is older")
            print(f"than the files on disk (build {disk}).")
            return 2
        print(f"Port {port} answered with HTTP {exc.code}; it does not look like Market Pulse.")
        return 3
    except (URLError, OSError, ValueError) as exc:
        print(f"Port {port} is taken, but nothing answered as Market Pulse ({type(exc).__name__}).")
        return 3
    started = running.get("started", "?")
    pid = running.get("pid", "?")
    if running.get("build") == disk:
        print(f"Market Pulse build {disk} is running (process {pid}, started {started}). It matches the files on disk.")
        return 0
    print(f"Market Pulse build {running.get('build')} is running (process {pid}, started {started}),")
    print(f"but the files on disk are build {disk}. The running copy does not have the latest code.")
    return 2


if __name__ == "__main__":
    raise SystemExit(main(int(sys.argv[1]) if len(sys.argv) > 1 else 8766))
