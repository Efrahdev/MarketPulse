"""Run a QA command against isolated offline sessions, and always stop them afterwards.

    python -B scripts/qa_session.py --session 8768 -- python -B scripts/rs_check.py --base http://127.0.0.1:8768
    python -B scripts/qa_session.py --session 8768 --session 8769=../baseline -- python -B scripts/rs_check.py
        --base http://127.0.0.1:8768 --legacy-base http://127.0.0.1:8769
    python -B scripts/qa_session.py --session 8768          (no command: hold the session until Ctrl+C)
    python -B scripts/qa_session.py --stop 8770             (stop a session left over from an earlier run)

Each --session PORT[=CLONE] starts `session.py --offline --port PORT --no-browser --lifeline` inside CLONE (default:
this checkout) and waits until it answers. Then the command after `--` runs. However it ends (passes, fails, raises,
Ctrl+C or a terminate signal), every session started here is stopped: the stdin pipe closes and a graceful
/api/control/shutdown is sent, then terminate, then kill. If this wrapper is itself killed outright, the closed pipe
still stops each session that has --lifeline (older clones without it get the shutdown request only).

Refused: ports 8766 and 8767 (the live install), and a port already in use (a leftover: use --stop).
Exit code: the command's; 130 when interrupted; 2 when a session fails to start; 1 when a port is still open after.
"""
from __future__ import annotations

import argparse
import json
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
SESSION = Path("src/market_pulse/session.py")
RESERVED = {8766: "the live dashboard", 8767: "the Control Centre"}


class Interrupted(Exception):
    """Ctrl+C, or a terminate signal."""


class StartFailed(Exception):
    pass


def say(text):
    print(f"[qa_session] {text}", flush=True)


def answers(port, timeout=1.0):
    """True when an HTTP server answers on the port (any status)."""
    try:
        with urlopen(f"http://127.0.0.1:{port}/api/build", timeout=timeout):
            return True
    except HTTPError:
        return True
    except (URLError, OSError, ValueError):
        return False


def listening(port, timeout=0.5):
    """True when anything accepts a connection on the port."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


def request_shutdown(port, reason="QA run finished"):
    base = f"http://127.0.0.1:{port}"
    request = Request(base + "/api/control/shutdown", data=json.dumps({"reason": reason}).encode(), method="POST",
                      headers={"Content-Type": "application/json", "Origin": base})
    try:
        with urlopen(request, timeout=5):
            return True
    except (HTTPError, URLError, OSError, ValueError):
        return False


def wait_closed(port, seconds):
    end = time.monotonic() + seconds
    while listening(port):
        if time.monotonic() > end:
            return False
        time.sleep(0.2)
    return True


class Session:
    """One offline session in one clone, started by this wrapper and stopped by it."""

    def __init__(self, port, clone=ROOT, python=sys.executable, ready_seconds=600.0, grace_seconds=60.0):
        self.port, self.clone, self.python = port, Path(clone).resolve(), python
        self.ready_seconds, self.grace_seconds = ready_seconds, grace_seconds
        self.process = None
        script = self.clone / SESSION
        self.lifeline = script.exists() and "--lifeline" in script.read_text(encoding="utf-8", errors="replace")

    def check(self):
        if self.port in RESERVED:
            raise StartFailed(f"port {self.port} is {RESERVED[self.port]}; use 8768 or above")
        if not (self.clone / SESSION).exists():
            raise StartFailed(f"{self.clone} has no {SESSION.as_posix()}")
        if listening(self.port):
            raise StartFailed(f"port {self.port} is already in use (a leftover session?). "
                              f"Stop it first: python -B scripts/qa_session.py --stop {self.port}")

    def start(self):
        command = [self.python, "-B", str(SESSION), "--offline", "--port", str(self.port), "--no-browser"]
        if self.lifeline:
            command.append("--lifeline")
        say(f"starting port {self.port} in {self.clone}" + ("" if self.lifeline else " (no --lifeline in this clone)"))
        self.process = subprocess.Popen(command, cwd=str(self.clone), stdin=subprocess.PIPE)
        end = time.monotonic() + self.ready_seconds
        while not answers(self.port):
            if self.process.poll() is not None:
                raise StartFailed(f"port {self.port}: session exited with code {self.process.returncode} before "
                                  "it answered")
            if time.monotonic() > end:
                raise StartFailed(f"port {self.port}: no answer after {self.ready_seconds:.0f} s")
            time.sleep(0.25)
        say(f"port {self.port} is answering (process {self.process.pid})")

    def stop(self):
        process = self.process
        if process is None:
            return
        if process.poll() is None:
            try:
                process.stdin.close()  # the lifeline: the session asks itself for a graceful stop
            except OSError:
                pass
            request_shutdown(self.port)
            try:
                process.wait(self.grace_seconds)
            except subprocess.TimeoutExpired:
                say(f"port {self.port}: no clean stop after {self.grace_seconds:.0f} s; terminating")
                process.terminate()
                try:
                    process.wait(10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
        say(f"port {self.port}: stopped (exit code {process.returncode})")


def parse_session(text):
    port, _, clone = text.partition("=")
    return int(port), Path(clone) if clone else ROOT


def interrupt(signum, frame):
    raise Interrupted(signal.Signals(signum).name)


def run(sessions, command, run_command=subprocess.call):
    """Start every session, run the command (or hold until Ctrl+C), then stop every session that was started."""
    handlers = {}
    for name in ("SIGTERM", "SIGBREAK"):
        if hasattr(signal, name):
            handlers[name] = signal.signal(getattr(signal, name), interrupt)
    code = 2
    try:
        for session in sessions:
            session.check()
        for session in sessions:
            session.start()
        if command:
            code = run_command(command)
        else:
            say("holding the sessions open; press Ctrl+C to stop them")
            while True:
                time.sleep(1)
    except StartFailed as exc:
        say(f"could not start: {exc}")
        code = 2
    except (KeyboardInterrupt, Interrupted) as exc:
        say(f"interrupted ({type(exc).__name__ if isinstance(exc, KeyboardInterrupt) else exc}); stopping")
        code = 130
    finally:
        for name, handler in handlers.items():
            signal.signal(getattr(signal, name), handler)
        for session in reversed(sessions):
            try:
                session.stop()
            except KeyboardInterrupt:  # a second Ctrl+C: stop waiting, end the process now
                if session.process is not None and session.process.poll() is None:
                    session.process.kill()
                    session.process.wait()
    open_ports = [s.port for s in sessions if s.process is not None and not wait_closed(s.port, 10)]
    if open_ports:
        say(f"still in use after stop: {open_ports}")
        return code or 1
    return code


def stop_port(port):
    if port in RESERVED:
        say(f"refused: port {port} is {RESERVED[port]}; use 04 - STOP MARKET PULSE for the live install")
        return 2
    if not listening(port):
        say(f"nothing listens on port {port}")
        return 0
    request_shutdown(port, "qa_session --stop")
    if wait_closed(port, 90):
        say(f"port {port} stopped")
        return 0
    say(f"port {port} still in use after 90 s")
    return 1


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    command = []
    if "--" in argv:
        at = argv.index("--")
        argv, command = argv[:at], argv[at + 1:]
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--session", action="append", default=[], type=parse_session, metavar="PORT[=CLONE]")
    parser.add_argument("--stop", type=int, metavar="PORT", help="stop a leftover session on this port, then exit")
    parser.add_argument("--python", default=sys.executable, help="interpreter for the sessions")
    parser.add_argument("--ready-seconds", type=float, default=600.0)
    args = parser.parse_args(argv)
    if args.stop is not None:
        return stop_port(args.stop)
    if not args.session:
        parser.error("give at least one --session PORT[=CLONE]")
    ports = [port for port, _ in args.session]
    if len(set(ports)) != len(ports):
        parser.error("each --session needs its own port")
    sessions = [Session(port, clone, args.python, args.ready_seconds) for port, clone in args.session]
    return run(sessions, command)


if __name__ == "__main__":
    raise SystemExit(main())
