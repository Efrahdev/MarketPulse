"""Plan step C5: every session a QA run starts is stopped, and leaves no listener, after a normal exit, a failure and an
interruption (Ctrl+C, a terminate signal, or the wrapper killed outright).

The wrapper (scripts/qa_session.py) is run against a fake clone whose src/market_pulse/session.py is a tiny HTTP
server, so no database, sign-in or real session is involved. The real session's --lifeline is tested on its own.
"""
import importlib.util
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from unittest import TestCase, mock, skipUnless

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("qa_session", ROOT / "scripts" / "qa_session.py")
qa = importlib.util.module_from_spec(spec)
spec.loader.exec_module(qa)

# Stands in for session.py. The mode file in its clone: normal | stubborn (ignores every stop) | crash (exits at once).
DUMMY = r'''
import argparse, json, sys, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
here = Path(__file__).resolve().parents[2]
mode = (here / "mode.txt").read_text().strip()
parser = argparse.ArgumentParser()
for flag in ("--offline", "--no-browser", "LIFELINE_FLAG"):
    parser.add_argument(flag, action="store_true")
parser.add_argument("--port", type=int)
args = parser.parse_args()
if mode == "crash":
    raise SystemExit(4)
stop, once = threading.Event(), threading.Lock()
def stopping(reason):  # the first stop request is recorded, before the main thread may exit
    with once:
        if mode != "stubborn" and not stop.is_set():
            (here / "stopped.txt").write_text(reason)
            stop.set()
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass
    def reply(self):
        body = b"{}"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def do_GET(self):
        self.reply()
    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", "0")))
        self.reply()
        if self.path == "/api/control/shutdown":
            stopping("shutdown")
server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
if getattr(args, "lifeline", False):
    def watch():
        sys.stdin.buffer.read()
        stopping("lifeline")
    threading.Thread(target=watch, daemon=True).start()
(here / "pid.txt").write_text(str(__import__("os").getpid()))
stop.wait()
server.shutdown()
server.server_close()
'''


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for(predicate, seconds=20.0):
    end = time.monotonic() + seconds
    while not predicate():
        if time.monotonic() > end:
            return False
        time.sleep(0.1)
    return True


class Clones(TestCase):
    def clone(self, mode="normal", lifeline=True):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        script = folder / "src" / "market_pulse" / "session.py"
        script.parent.mkdir(parents=True)
        script.write_text(DUMMY.replace("LIFELINE_FLAG", "--lifeline" if lifeline else "--unused"), encoding="utf-8")
        (folder / "mode.txt").write_text(mode)
        return folder

    def session(self, clone, **kw):
        port = free_port()
        session = qa.Session(port, clone, ready_seconds=30, **kw)
        self.addCleanup(self.reap, session)
        return session

    @staticmethod
    def reap(session):
        if session.process is not None and session.process.poll() is None:
            session.process.kill()
            session.process.wait()

    def assert_gone(self, session, how=("lifeline", "shutdown")):
        self.assertIsNotNone(session.process.returncode, "the session process is still running")
        self.assertFalse(qa.listening(session.port), f"port {session.port} still has a listener")
        if how:
            self.assertIn((session.clone / "stopped.txt").read_text(), how)


class ThreeExits(Clones):
    def test_normal_exit(self):
        session = self.session(self.clone())
        self.assertEqual(qa.run([session], [sys.executable, "-c", "pass"]), 0)
        self.assert_gone(session)
        self.assertEqual(session.process.returncode, 0)

    def test_failing_command_keeps_its_exit_code(self):
        session = self.session(self.clone())
        self.assertEqual(qa.run([session], [sys.executable, "-c", "raise SystemExit(3)"]), 3)
        self.assert_gone(session)

    def test_command_raising(self):
        session = self.session(self.clone())

        def boom(command):
            raise RuntimeError("the QA script crashed")

        with self.assertRaises(RuntimeError):
            qa.run([session], ["anything"], run_command=boom)
        self.assert_gone(session)

    def test_ctrl_c(self):
        session = self.session(self.clone())

        def interrupted(command):
            self.assertTrue(qa.listening(session.port))
            raise KeyboardInterrupt

        self.assertEqual(qa.run([session], ["anything"], run_command=interrupted), 130)
        self.assert_gone(session)

    def test_a_session_that_fails_to_start_stops_the_ones_already_started(self):
        first, second = self.session(self.clone()), self.session(self.clone("crash"))
        self.assertEqual(qa.run([first, second], [sys.executable, "-c", "pass"]), 2)
        self.assert_gone(first)
        self.assertEqual(second.process.returncode, 4)

    def test_a_session_that_ignores_every_stop_is_terminated(self):
        session = self.session(self.clone("stubborn"), grace_seconds=1)
        self.assertEqual(qa.run([session], [sys.executable, "-c", "pass"]), 0)
        self.assert_gone(session, how=None)
        self.assertNotEqual(session.process.returncode, 0)

    def test_an_older_clone_without_lifeline_is_stopped_by_request(self):
        session = self.session(self.clone(lifeline=False))
        self.assertFalse(session.lifeline)
        self.assertEqual(qa.run([session], [sys.executable, "-c", "pass"]), 0)
        self.assert_gone(session, how=("shutdown",))


class Refusals(Clones):
    def test_live_ports_are_refused(self):
        for port in (8766, 8767):
            session = qa.Session(port, self.clone())
            self.assertEqual(qa.run([session], [sys.executable, "-c", "pass"]), 2)
            self.assertIsNone(session.process)
            self.assertEqual(qa.stop_port(port), 2)

    def test_a_port_in_use_is_refused_and_left_alone(self):
        with socket.socket() as busy:
            busy.bind(("127.0.0.1", 0))
            busy.listen()
            session = qa.Session(busy.getsockname()[1], self.clone())
            self.assertEqual(qa.run([session], [sys.executable, "-c", "pass"]), 2)
            self.assertIsNone(session.process)

    def test_stop_ends_a_leftover(self):
        clone = self.clone()
        port = free_port()
        leftover = subprocess.Popen([sys.executable, "-B", str(qa.SESSION), "--offline", "--port", str(port)],
                                    cwd=str(clone), stdin=subprocess.DEVNULL)
        self.addCleanup(lambda: leftover.poll() is None and (leftover.kill(), leftover.wait()))
        self.assertTrue(wait_for(lambda: qa.listening(port)))
        self.assertEqual(qa.stop_port(port), 0)
        self.assertEqual(leftover.wait(20), 0)
        self.assertEqual((clone / "stopped.txt").read_text(), "shutdown")


class WrapperProcess(Clones):
    """The wrapper as its own process: a signal, or killed outright."""

    def start(self, clone):
        port = free_port()
        log = open(clone / "wrapper.log", "wb")
        self.addCleanup(log.close)
        wrapper = subprocess.Popen([sys.executable, "-B", str(ROOT / "scripts" / "qa_session.py"),
                                    "--session", f"{port}={clone}", "--ready-seconds", "30", "--", sys.executable,
                                    "-c", "import os, sys, time; open(sys.argv[1], 'w').write(str(os.getpid())); "
                                    "time.sleep(120)", str(clone / "command.txt")],
                                   stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
        self.addCleanup(lambda: wrapper.poll() is None and (wrapper.kill(), wrapper.wait()))
        self.addCleanup(self.kill_dummy, clone)
        self.assertTrue(wait_for(lambda: qa.listening(port) and (clone / "pid.txt").exists()), "never answered")
        return wrapper, port

    @staticmethod
    def kill_dummy(clone):
        """Cleanup only: after the wrapper is killed outright its command is left running (that is expected)."""
        for name in ("pid.txt", "command.txt"):
            try:
                os.kill(int((clone / name).read_text()), signal.SIGTERM)
            except (OSError, ValueError):
                pass

    def test_killed_outright_the_lifeline_still_stops_the_session(self):
        clone = self.clone()
        wrapper, port = self.start(clone)
        wrapper.kill()  # SIGKILL on Linux, TerminateProcess on Windows: no cleanup code runs
        wrapper.wait()
        self.assertTrue(wait_for(lambda: not qa.listening(port)), f"port {port} still has a listener")
        self.assertTrue(wait_for(lambda: (clone / "stopped.txt").exists()))
        self.assertEqual((clone / "stopped.txt").read_text(), "lifeline")

    @skipUnless(os.name == "posix", "signals to a single process; Ctrl+C itself is test_ctrl_c")
    def test_sigint_and_sigterm(self):
        for sig in (signal.SIGINT, signal.SIGTERM):
            with self.subTest(signal=sig.name):
                clone = self.clone()
                wrapper, port = self.start(clone)
                wrapper.send_signal(sig)
                self.assertEqual(wrapper.wait(60), 130, (clone / "wrapper.log").read_text())
                self.assertFalse(qa.listening(port))
                self.assertIn((clone / "stopped.txt").read_text(), ("lifeline", "shutdown"))


class RealSessionLifeline(TestCase):
    def test_closing_stdin_asks_for_a_graceful_stop(self):
        from market_pulse import session
        read, write = os.pipe()
        services = mock.Mock()
        try:
            thread = session.stop_when_stdin_closes(services, read)
            time.sleep(0.2)
            services.request_shutdown.assert_not_called()
            os.write(write, b"anything the wrapper writes is ignored\n")
            time.sleep(0.2)
            services.request_shutdown.assert_not_called()
            os.close(write)
            thread.join(10)
        finally:
            os.close(read)
        services.request_shutdown.assert_called_once_with("QA wrapper ended")

    def test_stopping_another_way_while_the_wrapper_holds_stdin_exits_cleanly(self):
        # 16 Dec 2026, Windows: a POSTed shutdown while qa_session.py still held the pipe ended the stop cleanly, then
        # the interpreter aborted at exit ("Fatal Python error: _enter_buffered_busy") because the lifeline thread sat
        # inside sys.stdin's buffered reader. Reading the descriptor itself leaves no lock for the exit to wait on.
        child = ("import sys, time; from unittest import mock; sys.path.insert(0, sys.argv[1]);"
                 "from market_pulse import session; session.stop_when_stdin_closes(mock.Mock()); time.sleep(0.3);"
                 "print('main thread done', flush=True)")
        for attempt in range(3):
            process = subprocess.Popen([sys.executable, "-B", "-c", child, str(ROOT / "src")], stdin=subprocess.PIPE,
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                code = process.wait(120)  # stdin is still held open here, as the wrapper held it
            finally:
                process.stdin.close()
            out, err = process.stdout.read(), process.stderr.read()
            process.stdout.close()
            process.stderr.close()
            self.assertEqual(code, 0, err)
            self.assertIn("main thread done", out)
            self.assertNotIn("Fatal Python error", err)

    def test_lifeline_is_refused_outside_offline_mode(self):
        for extra in ([], ["--managed"], ["--history-only"]):
            with self.subTest(mode=extra):
                done = subprocess.run([sys.executable, "-B", str(ROOT / "src/market_pulse/session.py"), "--lifeline",
                                       *extra], cwd=tempfile.gettempdir(), capture_output=True, text=True, timeout=120)
                self.assertEqual(done.returncode, 2)
                self.assertIn("--lifeline is for isolated offline QA sessions", done.stderr)
