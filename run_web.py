"""Loopback web interface with independent, short-lived workflow checkpoints."""
import hashlib
import json
import re
import secrets
import threading
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from langgraph.types import Command
from pydantic import ValidationError

from agent.graph import build_graph
from agent.nodes import ModelUnavailable
from agent.models import MarketBrief
from agent.preferences import LocalStore
from agent.state import initial_state
from agent.presentation import display, markdown
from run_cli import configured_workflow

ROOT = Path(__file__).resolve().parent
ASSETS = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/style.css": ("style.css", "text/css")}


def result(brief):
    return {"kind": "report", "brief": brief.model_dump(mode="json"), "markdown": markdown(brief), "display": display(brief)}


class SessionError(ValueError):
    """Only these fixed messages may be returned verbatim."""


class Session:
    """Bounded registry. Never hold the registry lock during graph execution."""

    def __init__(self, store, factory=configured_workflow):
        self.store, self.factory = store, factory
        self.lock = threading.Lock()
        self.runs = {}
        self.slots = threading.BoundedSemaphore(4)

    def preferences(self, owner):
        if owner is None:
            return self.store
        profile = hashlib.sha256(owner[0].encode()).hexdigest()
        root = self.store.path.parent if self.store.path else ROOT / "runs"
        return LocalStore(root / "profiles" / (profile + ".json"))

    def cleanup(self):
        with self.lock:
            self._expire()

    def _expire(self):
        now = time.monotonic()
        for key, run in list(self.runs.items()):
            if not run.lock.locked() and run.expires <= now:
                del self.runs[key]

    def handle(self, data, owner=None):
        action = data.get("action")
        key = data.get("workflow")
        with self.lock:
            self._expire()
            if action in ("preferences", "save", "forget"):
                store = self.preferences(owner)
                if action == "save":
                    store.save(data["preferences"])
                if action == "forget":
                    store.forget()
                return store.read()
            # In-process callers can address a pause by its single-use token.
            if owner is None and key is None:
                key = secrets.token_hex(16) if action == "start" else next(
                    (k for k, r in self.runs.items() if r.owner is None and r.pending
                     and r.pending[0] == data.get("token")), None)
            if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{32}", key):
                raise SessionError("Invalid request ID. Start a new request.")
            run = self.runs.get(key)
            if (run and run.owner != owner) or (not run and action != "start"):
                raise SessionError("Request unavailable or expired. Start a new request.")
            if action == "start" and not run:
                query, target, budget = data.get("query"), data.get("target"), data.get("budget")
                if (not isinstance(query, str) or not 1 <= len(query.strip()) <= 1000
                        or type(target) is not int or type(budget) is not int or not 1 <= target <= budget <= 375):
                    raise SessionError("Provide a request and a target within the record cap of 375.")
                if len(self.runs) >= 64:
                    raise SessionError("Workspace full. Try again after older requests expire.")
                run = Run(self.preferences(owner), self.factory, owner)
                self.runs[key] = run
            if not run.lock.acquire(blocking=False):
                return {"kind": "running", "workflow": key}
        try:
            if action == "status" or action == "start" and run.view:
                return run.view
            if action != "start":
                if not run.pending or data.get("token") != run.pending[0]:
                    raise SessionError("This step is no longer active. Refresh to see the latest step.")
                if action not in ("resume", "cancel"):
                    raise SessionError("Invalid action for this step.")
            if not self.slots.acquire(blocking=False):
                if action == "start":
                    run.view = dict(kind="stop", message="Workspace busy. Try a new request shortly.")
                    return run.view
                raise SessionError("Workspace busy. Try this step again shortly.")
            try:
                view = run.step(data)
            except Exception as exc:
                if run.pending:
                    raise SessionError("Check your answer and retry this step.") from None
                message = str(exc) if isinstance(exc, ModelUnavailable) else (
                    "Request stopped. Check inputs, provider access and quota before starting again.")
                view = dict(kind="stop", message=message)
            finally:
                self.slots.release()
            run.view = dict(view, workflow=key)
            run.expires = time.monotonic() + 1800
            return run.view
        finally:
            run.lock.release()


class Run:
    def __init__(self, store, factory, owner):
        self.store, self.factory, self.owner = store, factory, owner
        self.lock = threading.Lock()
        self.pending = self.view = None
        self.expires = time.monotonic() + 1800

    def step(self, data):
        action = data.get("action")
        if action == "start":
            query = data["query"]
            target, budget = data["target"], data["budget"]
            app = build_graph(self.factory(target, budget), self.store)
            config = {"configurable": {"thread_id": secrets.token_hex(16)},
                      "recursion_limit": 48, "max_concurrency": 3}
            value = dict(initial_state(query), review_plan=True,
                         use_preferences=data.get("use_preferences") is True)
        else:
            _, app, config, kind = self.pending
            if action == "cancel":
                self.pending = None
                return {"kind": "stop", "message": "Request cancelled."}
            answer = data.get("answer")
            if kind == "plan":
                if not isinstance(answer, dict):
                    raise ValueError
                answer = {"edits": answer}
            elif not isinstance(answer, str) or not 1 <= len(answer.strip()) <= 2000:
                raise ValueError
            value = Command(resume=answer)
        self.pending = None
        state = app.invoke(value, config)
        if state.get("stop_reason"):
            return {"kind": "stop", "message": state["stop_reason"]}
        if not state.get("__interrupt__"):
            return result(MarketBrief.model_validate(state["brief"]))
        pause = state["__interrupt__"][0].value
        if isinstance(pause, list):
            pause = {"kind": "questions", "questions": pause}
        token = secrets.token_urlsafe(24)
        self.pending = (token, app, config, pause["kind"])
        spent = sum(a["retrieved_count"] for a in state.get("search_history", []))
        return dict(pause, token=token, spent=spent)


class Handler(BaseHTTPRequestHandler):
    timeout = 15

    def reply(self, value, status=200, mime="application/json"):
        body = value if isinstance(value, bytes) else json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        for header in getattr(self, "cookies", []):
            self.send_header("Set-Cookie", header)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        # Never log request paths, headers or bodies.
        pass

    def identity(self, create=False):
        cookies = SimpleCookie(self.headers.get("Cookie", ""))
        self.cookies = []
        owner = []
        for name, lifetime in (("scout_profile", "; Max-Age=31536000"), ("scout_session", "")):
            value = cookies[name].value if name in cookies else ""
            if not re.fullmatch("[0-9a-f]{48}", value):
                if not create:
                    raise SessionError("Browser session missing. Reload with cookies enabled.")
                value = secrets.token_hex(24)
                self.cookies.append(f"{name}={value}; Path=/; HttpOnly; SameSite=Strict{lifetime}")
            owner.append(value)
        return tuple(owner)

    def do_GET(self):
        if self.headers.get("Host") != self.server.host:
            return self.reply({}, 403)
        if self.path == "/":
            self.identity(create=True)
        if self.path in ASSETS:
            filename, mime = ASSETS[self.path]
            return self.reply((ROOT / "web" / filename).read_bytes(), mime=mime)
        if self.path in ("/clear", "/ambiguous"):
            path = ROOT / "samples" / (self.path[1:] + "_run") / "brief.json"
            return self.reply(result(MarketBrief.model_validate_json(path.read_bytes())))
        self.reply({}, 404)

    def do_POST(self):
        if (self.path != "/api" or self.headers.get("Host") != self.server.host
                or self.headers.get("Origin") != "http://" + self.server.host
                or self.headers.get_content_type() != "application/json"):
            return self.reply({}, 403)
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= 16384:
                raise ValueError
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError
            response = self.server.session.handle(data, self.identity())
        except SessionError as exc:
            return self.reply({"error": str(exc)}, 409)
        except (ValueError, KeyError, TypeError, ValidationError):
            return self.reply({"error": "Check your input or start a fresh run if this session expired."}, 400)
        except Exception:
            return self.reply({"error": "Run interrupted. Check local configuration, provider access and quota."}, 502)
        self.reply(response)


class ScoutServer(ThreadingHTTPServer):
    def service_actions(self):
        self.session.cleanup()


def create_server(port=8765, session=None):
    server = ScoutServer(("127.0.0.1", port), Handler)
    server.host = f"127.0.0.1:{server.server_port}"
    server.session = session or Session(LocalStore())
    return server


if __name__ == "__main__":
    with create_server() as server:
        print(f"Talent Market Scout · http://{server.host}", flush=True)
        server.serve_forever()
