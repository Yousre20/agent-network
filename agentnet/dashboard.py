"""A local control page: watch agents work, see why, and stop them at any time."""
from __future__ import annotations

import json
import threading
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .attacks import ATTACKS, run_attack
from .brain import brain_from_settings
from .network import Refused
from .scenario import build_world
from .studyguide import to_markdown

PAGE = Path(__file__).with_name("dashboard.html")
PACE = 0.8  # seconds between steps, slow enough to follow and to press stop


class Control:
    """What the page's buttons do. One job runs at a time."""

    def __init__(self) -> None:
        self.brain = brain_from_settings()
        self.world = build_world(None, self.brain, PACE)
        self.output = ""
        self.report: dict | None = None
        self.busy = False
        self._lock = threading.Lock()

    def state(self) -> dict:
        return {
            **self.world.network.snapshot(),
            "brain": self.brain.label, "busy": self.busy, "output": self.output, "report": self.report,
        }

    def start_guide(self) -> None:
        if self.report:  # the last job was an attack, so go back to a clean network
            self.world, self.report = build_world(None, self.brain, PACE), None
        self._start(self._make_guide)

    def start_attack(self, name: str) -> None:
        if name not in ATTACKS:
            raise Refused("unknown attack")
        self._start(lambda: self._attack(name))

    def _start(self, job) -> None:
        with self._lock:
            if self.busy:
                raise Refused("something is already running")
            self.busy = True
        self.output = ""

        def work() -> None:
            try:
                job()
            except Refused as error:
                self.output = f"Stopped: {error}."
            finally:
                self.busy = False

        threading.Thread(target=work, daemon=True).start()

    def _make_guide(self) -> None:
        contract = self.world.request_guide()
        self.output = to_markdown(contract.result) if contract else "No agent could finish this guide."

    def _attack(self, name: str) -> None:
        world, report = run_attack(name)
        self.world, self.report = world, asdict(report)


def make_server(port: int, control: Control) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if not self._local():
                return
            if self.path == "/":
                self._reply(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            elif self.path == "/api/state":
                self._json(200, control.state())
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self) -> None:
            # Other websites cannot send this header, so they cannot press the buttons.
            if not self._local():
                return
            if self.headers.get("X-Agentnet") != "1":
                return self._json(403, {"error": "missing header"})
            try:
                size = min(int(self.headers.get("Content-Length", 0)), 10_000)
                body = json.loads(self.rfile.read(size) or b"{}")
                actions = {
                    "/api/guide": lambda: control.start_guide(),
                    "/api/attack": lambda: control.start_attack(body["name"]),
                    "/api/stop": lambda: control.world.network.stop(body.get("agent")),
                    "/api/resume": lambda: control.world.network.resume(body.get("agent")),
                }
                if self.path not in actions:
                    return self._json(404, {"error": "not found"})
                actions[self.path]()
                self._json(200, {"ok": True})
            except Refused as error:
                self._json(409, {"error": str(error)})
            except (KeyError, ValueError, AttributeError, TypeError):
                self._json(400, {"error": "bad request"})

        def _local(self) -> bool:
            if self.headers.get("Host", "").rsplit(":", 1)[0] in ("127.0.0.1", "localhost"):
                return True
            self._json(403, {"error": "local use only"})
            return False

        def _json(self, status: int, value: dict) -> None:
            self._reply(status, json.dumps(value).encode(), "application/json")

        def _reply(self, status: int, content: bytes, kind: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def log_message(self, *args) -> None:
            pass

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def serve(port: int) -> None:
    server = make_server(port, Control())
    print(f"Open http://127.0.0.1:{port} in your browser. Press Ctrl+C here to quit.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()
