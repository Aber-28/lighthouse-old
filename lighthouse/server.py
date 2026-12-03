"""HTTP server: the web page plus a small JSON API. Local only unless started with --lan."""

import hmac
import json
import os
import re
import secrets
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import VERSION
from .engine import Engine
from .providers import CLI_NAMES, SIGN_IN_HELP, signin
from .store import Store
from .tools import Tools

WEB = os.path.join(os.path.dirname(__file__), "web")
STATIC = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/style.css": ("style.css", "text/css"), "/logo.svg": ("logo.svg", "image/svg+xml"),
          "/favicon.svg": ("favicon.svg", "image/svg+xml")}


def home_dir():
    home = os.environ.get("LIGHTHOUSE_HOME") or os.path.expanduser("~/.lighthouse")
    os.makedirs(home, mode=0o700, exist_ok=True)
    return home


def lan_ip():
    """This computer's address on the local network (no traffic is sent)."""
    import socket
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sk:
            sk.connect(("192.0.2.1", 9))
            return sk.getsockname()[0]
    except OSError:
        return "<this-computer>"


SIGN_IN_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Lighthouse</title>
<link rel="icon" href="/favicon.svg" type="image/svg+xml"><link rel="stylesheet" href="/style.css"></head>
<body><main class="signin"><img src="/favicon.svg" alt="" width="72" height="72"><h1>Lighthouse</h1>
<form method="get" action="/" class="form"><label>Access code
<input name="token" autocomplete="current-password" required autofocus></label>
{error}<button class="primary">Open</button></form>
<p class="small muted">On the Lighthouse computer, run <code>lighthouse token</code> to see the code.</p></main></body></html>"""


def access_token(home):
    path = os.path.join(home, "token")
    if not os.path.exists(path):
        with open(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600), "w") as f:
            f.write(secrets.token_urlsafe(24))
    with open(path) as f:
        return f.read().strip()


class App:
    def __init__(self, home, lan=False):
        self.home = home
        self.lan = lan
        self.token = access_token(home)
        self.store = Store(os.path.join(home, "lighthouse.db"))
        self.engine = Engine(self.store, home)
        self.tools = Tools()

    def state(self):
        roles = self.store.roles()
        busy = {tid: rid for rid, tid in self.engine.busy.items()}
        skills = []
        for r in roles:
            r["spent"] = round(self.store.spent_this_month(r["id"]), 4)
            r["working_on"] = self.engine.busy.get(r["id"])
            own = self.engine.skills(r)
            r["skills"] = len(own)
            skills += own
        skills.sort(key=lambda s: -s["mtime"])
        return {"version": VERSION, "roles": roles, "tasks": self.store.tasks(), "skills": skills[:30],
                "providers": {k: {**provider_info(k), "job": self.tools.view(k)} for k in CLI_NAMES},
                "running": list(busy)}


INSTALL_HELP = {
    "claude": "Click \"Claude Code\" at the top to install it and sign in with your Claude subscription.",
    "codex": "Click \"Codex\" at the top to install it and sign in with your ChatGPT account.",
}


def provider_info(cli):
    st = signin(cli)
    return {"name": CLI_NAMES[cli], **st, "help": INSTALL_HELP[cli] if st["text"] == "not installed" else SIGN_IN_HELP[cli]}


def make_handler(app):
    class Handler(BaseHTTPRequestHandler):
        server_version = "Lighthouse/" + VERSION

        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype="application/json", extra=None):
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _allowed(self):
            """Local mode: only this computer's own addresses (stops DNS-rebinding tricks).
            LAN mode: the access token, from a cookie or the ?token= link."""
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]")
            local_host = host in ("127.0.0.1", "localhost", "::1")
            if not app.lan or self.client_address[0] in ("127.0.0.1", "::1"):
                return local_host
            jar = cookies.SimpleCookie(self.headers.get("Cookie") or "")
            got = jar["lighthouse"].value if "lighthouse" in jar else ""
            got = got or self.headers.get("X-Lighthouse-Token", "")
            return hmac.compare_digest(got, app.token)

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n > 1_000_000:
                raise ValueError("Too large")
            return json.loads(self.rfile.read(n) or b"{}")

        def do_GET(self):
            url = urlparse(self.path)
            q = parse_qs(url.query)
            if app.lan and q.get("token") and hmac.compare_digest(q["token"][0], app.token):
                return self._send(302, b"", "text/plain", {
                    "Location": "/", "Set-Cookie": f"lighthouse={app.token}; HttpOnly; SameSite=Strict; Path=/; Max-Age=31536000"})
            if not self._allowed():
                if url.path in ("/favicon.svg", "/style.css"):  # the sign-in page needs these
                    name, ctype = STATIC[url.path]
                    with open(os.path.join(WEB, name), "rb") as f:
                        return self._send(200, f.read(), ctype)
                if url.path.startswith("/api/") or not app.lan:
                    return self._send(403, {"error": "Sign in first"} if app.lan else
                                      b"Lighthouse only accepts this computer's own address.", "application/json" if app.lan else "text/plain")
                err = '<p class="error">That code is not right.</p>' if q.get("token") else ""
                return self._send(401 if q.get("token") else 200, SIGN_IN_PAGE.format(error=err).encode(), "text/html")
            if url.path in STATIC:
                name, ctype = STATIC[url.path]
                with open(os.path.join(WEB, name), "rb") as f:
                    return self._send(200, f.read(), ctype)
            if url.path == "/api/state":
                return self._send(200, app.state())
            m = re.fullmatch(r"/api/tasks/(\d+)", url.path)
            if m:
                task = app.store.task(int(m.group(1)))
                if not task:
                    return self._send(404, {"error": "No such task"})
                task["log"] = app.store.task_log(task["id"])
                return self._send(200, task)
            if url.path == "/api/skill":
                role = app.store.role(int(q.get("role", ["0"])[0]))
                name = os.path.basename(q.get("name", [""])[0])
                path = os.path.join(app.engine.workspace(role), "skills", name) if role else ""
                if not role or not name.endswith(".md") or not os.path.isfile(path):
                    return self._send(404, {"error": "No such skill"})
                with open(path, errors="replace") as f:
                    return self._send(200, {"role": role["name"], "name": name, "content": f.read()})
            self._send(404, {"error": "Not found"})

        def do_POST(self):
            # A custom header cannot be sent cross-site without permission, so other websites can't post here.
            if not self._allowed() or self.headers.get("X-Lighthouse") != "1":
                return self._send(403, {"error": "Not allowed"})
            try:
                body = self._body()
            except ValueError:
                return self._send(400, {"error": "Bad request"})
            path = urlparse(self.path).path
            s, e = app.store, app.engine

            if path == "/api/roles":
                err = check_role(body)
                if err:
                    return self._send(400, {"error": err})
                other = s.role_by_name(body["name"])
                rid = body.get("id")
                if other and other["id"] != rid:
                    return self._send(400, {"error": "A role with that name exists."})
                return self._send(200, {"id": s.save_role(body, rid)})
            m = re.fullmatch(r"/api/roles/(\d+)/delete", path)
            if m:
                rid = int(m.group(1))
                if rid in e.busy:
                    return self._send(400, {"error": "That role is working. Cancel its task first."})
                s.delete_role(rid)
                return self._send(200, {"ok": True})
            if path == "/api/tasks":
                title = str(body.get("title", "")).strip()
                role = s.role(int(body.get("role_id") or 0))
                if not title or not role:
                    return self._send(400, {"error": "Give the task a title and pick a role."})
                tid = s.add_task(title[:200], str(body.get("details", ""))[:20000], role["id"])
                s.log(tid, "you", "Created")
                return self._send(200, {"id": tid})
            m = re.fullmatch(r"/api/tools/(claude|codex)/(install|login|code|cancel)", path)
            if m:
                cli, action = m.groups()
                t = app.tools
                ok, err = (t.install(cli) if action == "install" else t.login(cli) if action == "login"
                           else t.send_code(cli, str(body.get("code", ""))[:500]) if action == "code" else t.cancel(cli))
                return self._send(200 if ok else 400, {"ok": ok, "error": err})
            m = re.fullmatch(r"/api/tasks/(\d+)/(answer|cancel|retry)", path)
            if m:
                tid, action = int(m.group(1)), m.group(2)
                if not s.task(tid):
                    return self._send(404, {"error": "No such task"})
                if action == "answer":
                    ok = e.answer(tid, bool(body.get("approve")), str(body.get("note", ""))[:5000])
                    return self._send(200 if ok else 400, {"ok": ok})
                (e.cancel if action == "cancel" else e.retry)(tid)
                return self._send(200, {"ok": True})
            self._send(404, {"error": "Not found"})

    return Handler


def check_role(b):
    if not str(b.get("name", "")).strip() or len(b["name"]) > 40:
        return "Give the role a name (up to 40 characters)."
    b["name"] = b["name"].strip()
    if b.get("provider", "claude") not in CLI_NAMES:
        return "The AI must be claude or codex."
    if b.get("access", "safe") not in ("safe", "full"):
        return "Access must be safe or full."
    try:
        b["budget"] = max(0.0, float(b.get("budget") or 0))
    except ValueError:
        return "The budget must be a number."
    b["model"] = re.sub(r"[^\w.:\-\[\]]", "", str(b.get("model", "")))[:60]
    b["job"] = str(b.get("job", ""))[:300]
    if "id" in b:
        b["id"] = int(b["id"]) if b["id"] else None
    return None


def serve(port=7788, lan=False):
    home = home_dir()
    app = App(home, lan)
    app.engine.start()
    host = "0.0.0.0" if lan else "127.0.0.1"
    httpd = ThreadingHTTPServer((host, port), make_handler(app))
    httpd.daemon_threads = True
    print(f"Lighthouse {VERSION} is running: http://127.0.0.1:{port}", flush=True)
    if lan:
        print(f"From other devices: http://{lan_ip()}:{port}  (access code: run `lighthouse token`)", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
