"""Command behind the numbered launchers in the project root (01 to 04). Plain messages only.

    control.py start       start everything (Control Centre, dashboard server, then every part that applies)
    control.py dashboard   open the dashboard, starting the dashboard server first if needed
    control.py centre      open the Control Centre
    control.py stop        stop everything gracefully (live minutes saved), then close the Control Centre
    control.py status      print what is running

Never starts a second copy of anything: it asks what is running first (OS locks, ports), and the
Control Centre and the session each refuse to run twice.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
import webbrowser

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse.control.instance import (CONTROL_PORT, SESSION_PORT, control_lock, port_listening,  # noqa: E402
                                           session_lock)

CENTRE = f"http://127.0.0.1:{CONTROL_PORT}"
DASHBOARD = f"http://127.0.0.1:{SESSION_PORT}/"


def say(text=""):
    print(text, flush=True)


def call(base, path, body=None, timeout=10):
    request = Request(base + path, data=None if body is None else json.dumps(body).encode(),
                      method="GET" if body is None else "POST",
                      headers={"Content-Type": "application/json", "Origin": base})
    try:
        with urlopen(request, timeout=timeout) as response:
            return response.status, json.loads(response.read() or b"{}")
    except HTTPError as exc:
        try:
            return exc.code, json.loads(exc.read() or b"{}")
        except ValueError:
            return exc.code, {}
    except (URLError, OSError, ValueError):
        return 0, None


def centre_up():
    code, _ = call(CENTRE, "/api/state", timeout=8)
    return code == 200


def ensure_centre():
    """Start the Control Centre in the background (no window) unless it is already running."""
    if centre_up():
        return True
    if not control_lock().held_elsewhere():
        scripts = ROOT / ".venv" / "Scripts"
        pythonw = scripts / "pythonw.exe"
        python = str(pythonw if pythonw.exists() else Path(sys.executable).with_name("pythonw.exe")) \
            if os.name == "nt" else sys.executable
        if os.name == "nt" and not Path(python).exists():
            python = sys.executable
        flags = (subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP) if os.name == "nt" else 0
        subprocess.Popen([python, "-I", str(ROOT / "src/market_pulse/control/supervisor.py")], cwd=str(ROOT),
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=flags, close_fds=True, start_new_session=os.name != "nt")
        say("Starting the Control Centre...")
    for _ in range(40):
        if centre_up():
            return True
        time.sleep(0.5)
    if port_listening(CONTROL_PORT):
        say(f"Port {CONTROL_PORT} is used by another program, so the Control Centre cannot start.")
    else:
        say("The Control Centre did not start. See runtime\\logs\\control_centre.log.")
    return False


def follow(job_name, until_ready=False, limit=600):
    """Print the steps of the Control Centre's current job until it finishes."""
    shown = 0
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        code, state = call(CENTRE, "/api/state", timeout=8)
        if code != 200:
            time.sleep(1)
            continue
        job = state.get("job") or {}
        if job.get("name") != job_name:
            time.sleep(0.5)
            continue
        steps = job.get("steps", [])
        for step in steps[shown:]:
            if step["state"] != "running":
                mark = {"done": "OK  ", "failed": "FAIL", "waiting": "NEXT"}.get(step["state"], "    ")
                say(f"  [{mark}] {step['text']}")
                shown += 1
            else:
                break
        if job.get("finished"):
            for step in steps[shown:]:
                say(f"  [{'OK  ' if step['state'] == 'done' else 'FAIL'}] {step['text']}")
            return job.get("ok", False), state
        time.sleep(1)
    say("  Still working; the Control Centre page shows the progress.")
    return None, None


def start():
    if not ensure_centre():
        return 1
    code, reply = call(CENTRE, "/api/action/start_all", {})
    if code != 200:
        say((reply or {}).get("error") or "The Control Centre did not accept Start All.")
        webbrowser.open(CENTRE + "/")
        return 1
    say("Starting Market Pulse:")
    ok, _ = follow("start_all", limit=240)
    webbrowser.open(CENTRE + "/")
    if ok:
        say("")
        say("The Control Centre is open in your browser. If it asks, sign in to Kite there.")
    return 0 if ok is not False else 1


def dashboard():
    code, _ = call(f"http://127.0.0.1:{SESSION_PORT}", "/api/build", timeout=5)
    if code == 200:
        webbrowser.open(DASHBOARD)
        say("Dashboard opened in your browser.")
        return 0
    say("Market Pulse is not running yet: starting the dashboard server (stored data; sign in later for live prices).")
    if not ensure_centre():
        return 1
    code, reply = call(CENTRE, "/api/action/server_start", {})
    if code != 200:
        say((reply or {}).get("error") or "The Control Centre did not accept the start.")
        return 1
    ok, _ = follow("server_start", limit=240)
    if ok:
        webbrowser.open(DASHBOARD)
        say("Dashboard opened in your browser.")
        return 0
    return 1


def centre():
    if not ensure_centre():
        return 1
    webbrowser.open(CENTRE + "/")
    say("Control Centre opened in your browser.")
    return 0


def stop():
    if centre_up():
        code, reply = call(CENTRE, "/api/action/stop_all", {})
        if code != 200:
            say((reply or {}).get("error") or "The Control Centre did not accept Stop.")
            return 1
        say("Stopping Market Pulse (live minutes are saved first; this can take a minute):")
        ok, _ = follow("stop_all", limit=480)
        if ok:
            call(CENTRE, "/api/action/quit", {})
            say("Control Centre closed. Everything is stopped.")
        return 0 if ok else 1
    # No Control Centre: talk to the session directly.
    if session_lock().held_elsewhere() or port_listening(SESSION_PORT):
        code, reply = call(f"http://127.0.0.1:{SESSION_PORT}", "/api/control/shutdown", {"reason": "04 STOP"})
        if code == 404:
            say("An older Market Pulse is running in a console window. Click that window and press Ctrl+C:")
            say("it saves its candles first. Press Ctrl+C again when it says live collection ended.")
            return 1
        if code != 200:
            say("Market Pulse did not answer the stop request. Open 03 - CONTROL CENTRE > System Diagnostics.")
            return 1
        say("Stopping Market Pulse (live minutes are saved first)...")
        for _ in range(480):
            if not session_lock().held_elsewhere() and not port_listening(SESSION_PORT):
                say("Market Pulse stopped cleanly.")
                return 0
            time.sleep(1)
        say("Market Pulse is still closing. Check 03 - CONTROL CENTRE.")
        return 1
    say("Market Pulse is not running.")
    return 0


def status():
    code, state = call(CENTRE, "/api/state", timeout=8)
    if code != 200:
        running = session_lock().held_elsewhere() or port_listening(SESSION_PORT)
        say("Control Centre: not running")
        say("Market Pulse session: " + ("running" if running else "not running"))
        return 0
    session = state["session"]
    say(f"Control Centre: running (process {state['supervisor']['pid']})")
    say(f"Market Pulse session: {session['state']}" + (f" (process {session['pid']}, {session['mode']})" if session.get("pid") else ""))
    for name, card in state["components"].items():
        say(f"  {name:10} process: {card['process']['label']:45} data: {card['data']['label']}")
    return 0


def main(argv):
    commands = {"start": start, "dashboard": dashboard, "centre": centre, "stop": stop, "status": status}
    if len(argv) != 2 or argv[1] not in commands:
        say(__doc__)
        return 2
    return commands[argv[1]]()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
