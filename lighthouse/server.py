"""HTTP server: the web page plus a small JSON API. Local only unless started with --lan."""

import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import VERSION
from .engine import Engine
from .names import MAX_CUSTOM, THEMES, normalise
from . import providers
from .providers import CLI_NAMES, SIGN_IN_HELP, signin
from .store import Store
from .tools import Tools
from .updater import Updater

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


PAGE = """<!doctype html><html lang="en" data-theme="{theme}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Lighthouse</title>
<link rel="icon" href="/favicon.svg" type="image/svg+xml"><link rel="stylesheet" href="/style.css"></head>
<body><main class="signin"><img src="/favicon.svg" alt="" width="64" height="64"><h1>Lighthouse</h1>{body}</main></body></html>"""

CODE_FORM = """<form method="get" action="/" class="form"><p>First time here? Enter the access code the installer showed you.</p>
<label>Access code <input name="token" autocomplete="off" required autofocus></label>
{error}<button class="primary">Continue</button></form>
<p class="small muted">On the Lighthouse computer, run <code>lighthouse token</code> to see it again.</p>"""

LOGIN_FORM = """<form method="post" action="/login" class="form">
<label>Username <input name="username" autocomplete="username" required autofocus></label>
<label>Password <input name="password" type="password" autocomplete="current-password" required></label>
{error}<button class="primary">Sign in</button></form>
<p class="small muted">Forgot it? On the Lighthouse computer run <code>lighthouse password</code>.</p>"""


FAILS = {}   # device address -> times of wrong passwords


def hash_password(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 240_000)
    return {"salt": salt.hex(), "hash": digest.hex(), "iter": 240_000}


def check_password(account, password):
    if not account:
        return False
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(account["salt"]), account["iter"])
    return hmac.compare_digest(digest.hex(), account["hash"])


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
        self.tools = Tools(home)
        from .vault import Vault
        self.vault = Vault(home)
        self.engine.vault = self.vault
        self.updater = Updater()
        providers.USAGE.update(self.store.get("usage", {}))   # last known figures, until the next run updates them
        self.saved_usage = json.dumps(providers.USAGE, sort_keys=True)
        self.checking_usage = set()
        self.selftest = {}

    def setup(self):
        s = self.store
        acc = s.get("account")
        return {"done": bool(s.get("setup_done", False)), "account": acc["username"] if acc else "",
                "name_themes": self.engine.name_choice()[0], "name_customs": self.engine.name_choice()[1],
                "max_custom": MAX_CUSTOM,
                "theme": s.get("theme", "harbour"), "themes": THEMES, "lan": self.lan,
                "access_default": s.get("access_default", "cautious"),
                "max_attempts": s.get("max_attempts", 3), "task_minutes": s.get("task_minutes", 30),
                "rollback": s.get("rollback_note", ""),
                "meeting_on": s.get("meeting_on", True), "phase_gate": s.get("phase_gate", True),
                "auto_merge_projects": s.get("auto_merge_projects", True), "setup_notes": s.get("setup_notes", ""), "meeting_time": s.get("meeting_time", "08:30"),
                "briefing": self.engine.latest_briefing(), "meeting_busy": getattr(self.engine, "_meeting_busy", False),
                "meeting_error": s.get("meeting_error", ""),
                "vault_locked": self.vault.locked, "vault_expiring": self.vault.expiring()}

    def run_self_test(self, cli):
        """Settings › AI: checks the AI can really run commands here, look-only and with full access."""
        if self.selftest.get(cli, {}).get("running") or not signin(cli)["ok"]:
            return
        self.selftest[cli] = {"running": True, "results": [], "at": time.time()}

        def go():
            try:
                for access in ("full", "readonly"):
                    self.selftest[cli]["results"].append(providers.self_test(cli, access))
            except Exception as e:
                self.selftest[cli]["results"].append({"access": "?", "ok": False, "error": str(e), "events": []})
            finally:
                self.selftest[cli]["running"] = False
        threading.Thread(target=go, daemon=True).start()

    def check_usage(self, cli):
        """Runs a tiny request so the AI reports its current limits (uses a sliver of the quota)."""
        import tempfile
        if cli in self.checking_usage or not signin(cli)["ok"]:
            return
        self.checking_usage.add(cli)

        def go():
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    providers.runner(cli)("Reply with just: ok", tmp, model="haiku" if cli == "claude" else "",
                                          access="readonly")
            except (providers.ProviderError, OSError):
                pass
            finally:
                self.checking_usage.discard(cli)
        threading.Thread(target=go, daemon=True).start()

    def state(self):
        roles = self.store.roles()
        now = json.dumps(providers.USAGE, sort_keys=True)
        if now != self.saved_usage:
            self.store.set("usage", providers.USAGE)
            self.saved_usage = now
        busy = {tid: rid for rid, tid in self.engine.busy.items()}
        skills = []
        for r in roles:
            r["has_profile"] = bool(r.pop("profile", "").strip())
            r.pop("extra", None)
            r["spent"] = round(self.store.spent_this_month(r["id"]), 4)
            r["working_on"] = self.engine.busy.get(r["id"])
            own = self.engine.skills(r)
            r["skills"] = len(own)
            skills += own
        skills.sort(key=lambda s: -s["mtime"])
        return {"version": VERSION, "roles": roles, "tasks": self.store.tasks(), "skills": skills[:30],
                "providers": {k: {**provider_info(k), "job": self.tools.view(k), "usage": providers.USAGE.get(k),
                                  "checking_usage": k in self.checking_usage, "selftest": self.selftest.get(k),
                                  "limited_until": self.engine.limited.get(k) if self.engine.limited_now(k) else None}
                              for k in CLI_NAMES},
                "running": list(busy), "setup": self.setup(), "update": self.updater.info,
                "paused": self.engine.paused}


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
            self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def _cookie(self, name):
            jar = cookies.SimpleCookie(self.headers.get("Cookie") or "")
            return jar[name].value if name in jar else ""

        def _local(self):
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]")
            return self.client_address[0] in ("127.0.0.1", "::1") and host in ("127.0.0.1", "localhost", "::1")

        def _allowed(self):
            """Every request needs to be signed in, even from this computer: AI agents run here too, and they must
            not be able to use Lighthouse's own controls (approve their own work, open the vault).
            Signed in means: a session cookie (username and password, or the access-code link), or the access code
            as a Bearer token (the lighthouse command uses that). Before an account exists, this computer itself
            is let in so the setup wizard can run."""
            if not app.lan and not self._local():
                return False
            if app.store.session_ok(self._cookie("lh_session")):
                return True
            auth = self.headers.get("Authorization") or ""
            if auth.startswith("Bearer ") and hmac.compare_digest(auth[7:].strip(), app.token):
                return True
            if self._local() and not app.store.get("account"):
                return True
            return bool(app.lan and self._cookie("lighthouse")) and hmac.compare_digest(self._cookie("lighthouse"), app.token)

        def _page(self, code, body):
            html = PAGE.format(theme=app.store.get("theme", "harbour"), body=body)
            return self._send(code, html.encode(), "text/html")

        def _new_session(self):
            sid = secrets.token_urlsafe(32)
            app.store.add_session(sid)
            return f"lh_session={sid}; HttpOnly; SameSite=Lax; Path=/; Max-Age={30 * 86400}"

        def _body(self):
            n = int(self.headers.get("Content-Length") or 0)
            if n > 2_500_000:
                raise ValueError("Too large")
            return json.loads(self.rfile.read(n) or b"{}")

        def do_GET(self):
            url = urlparse(self.path)
            q = parse_qs(url.query)
            if (app.lan or self._local()) and q.get("token") and hmac.compare_digest(q["token"][0], app.token):
                # The access code works until an account exists, and afterwards as a way back in.
                return self._send(302, b"", "text/plain", {"Location": "/", "Set-Cookie": self._new_session()})
            if not self._allowed():
                if url.path in ("/favicon.svg", "/style.css") or url.path.startswith("/fonts/"):
                    return self._static(url.path)
                if url.path.startswith("/api/"):
                    return self._send(403, {"error": "Sign in first"})
                if not app.lan and not self._local():
                    return self._send(403, b"Lighthouse only accepts this computer's own address.", "text/plain")
                if app.store.get("account"):
                    return self._page(200, LOGIN_FORM.format(error=""))
                err = '<p class="error">That code is not right.</p>' if q.get("token") else ""
                return self._page(401 if q.get("token") else 200, CODE_FORM.format(error=err))
            if url.path in STATIC or url.path.startswith("/fonts/"):
                return self._static(url.path)
            if url.path == "/api/state":
                st = app.state()
                st["setup"]["local"] = self._local()
                return self._send(200, st)
            m = re.fullmatch(r"/api/projects/(\d+)", url.path)
            if m:
                view = app.engine.project_view(int(m.group(1)))
                return self._send(200, view) if view else self._send(404, {"error": "No such project"})
            m = re.fullmatch(r"/api/tasks/(\d+)", url.path)
            if m:
                task = app.store.task(int(m.group(1)))
                if not task:
                    return self._send(404, {"error": "No such task"})
                task["log"] = app.store.task_log(task["id"])
                return self._send(200, task)
            if url.path == "/api/vault":
                v = app.vault
                return self._send(200, {"locked": v.locked, "mode": v.mode, "secrets": v.listing(),
                                        "log": app.store.vault_history(60)})
            if url.path == "/api/briefings":
                return self._send(200, list(reversed(app.store.get("briefings", []))))
            m = re.fullmatch(r"/avatars/(\d+)", url.path)
            if m:
                from . import avatars
                role = app.store.role(int(m.group(1)))
                if not role:
                    return self._send(404, b"", "text/plain")
                path = avatars.find_file(app.home, role["id"])
                if path:
                    ext = path.rsplit(".", 1)[1]
                    ctype = {"jpg": "image/jpeg", "svg": "image/svg+xml"}.get(ext, f"image/{ext}")
                    with open(path, "rb") as f:
                        return self._send(200, f.read(), ctype, {"Cache-Control": "max-age=86400"})
                return self._send(200, avatars.initials_svg(role["name"]), "image/svg+xml")
            m = re.fullmatch(r"/api/roles/(\d+)", url.path)
            if m:
                role = app.store.role(int(m.group(1)))
                if not role:
                    return self._send(404, {"error": "No such agent"})
                role["skill_list"] = app.engine.skills(role)
                return self._send(200, role)
            if url.path == "/api/skill":
                role = app.store.role(int(q.get("role", ["0"])[0]))
                name = os.path.basename(q.get("name", [""])[0])
                path = os.path.join(app.engine.workspace(role), "skills", name) if role else ""
                if not role or not name.endswith(".md") or not os.path.isfile(path):
                    return self._send(404, {"error": "No such skill"})
                with open(path, errors="replace") as f:
                    return self._send(200, {"role": role["name"], "name": name, "content": f.read()})
            self._send(404, {"error": "Not found"})

        def _static(self, path):
            if path.startswith("/fonts/"):
                name = os.path.basename(path)
                full = os.path.join(WEB, "fonts", name)
                if not re.fullmatch(r"[\w.-]+\.woff2", name) or not os.path.isfile(full):
                    return self._send(404, b"", "text/plain")
                with open(full, "rb") as f:
                    return self._send(200, f.read(), "font/woff2", {"Cache-Control": "max-age=604800"})
            name, ctype = STATIC[path]
            with open(os.path.join(WEB, name), "rb") as f:
                data = f.read()
            if name == "index.html":  # paint the chosen theme straight away, without a flash
                data = data.replace(b"__THEME__", app.store.get("theme", "harbour").encode())
            return self._send(200, data, ctype)

        def _locked(self):
            """Guardrail: after 5 wrong passwords from one device (or 20 overall) in 15 minutes, wait."""
            now = time.time()
            for k in list(FAILS):
                FAILS[k] = [t for t in FAILS[k] if now - t < 900]
            mine = FAILS.get(self.client_address[0], [])
            everyone = sum(len(v) for v in FAILS.values())
            if len(mine) >= 5 or everyone >= 20:
                oldest = min(mine or [t for v in FAILS.values() for t in v])
                return max(1, int((900 - (now - oldest)) // 60) + 1)
            return 0

        def _login(self):
            wait = self._locked()
            if wait:
                return self._page(429, LOGIN_FORM.format(error=f'<p class="error">Too many wrong tries. Try again in {wait} minute{"s" if wait > 1 else ""}.</p>'))
            from urllib.parse import parse_qs as pq
            n = int(self.headers.get("Content-Length") or 0)
            form = pq(self.rfile.read(min(n, 10000)).decode(errors="replace"))
            user = (form.get("username") or [""])[0].strip()
            pw = (form.get("password") or [""])[0]
            acc = app.store.get("account")
            if acc and hmac.compare_digest(user.lower(), acc["username"].lower()) and check_password(acc, pw):
                return self._send(303, b"", "text/plain", {"Location": "/", "Set-Cookie": self._new_session()})
            FAILS.setdefault(self.client_address[0], []).append(time.time())
            time.sleep(1.5)  # slows down guessing
            return self._page(401, LOGIN_FORM.format(error='<p class="error">Wrong username or password.</p>'))

        def do_POST(self):
            if urlparse(self.path).path == "/login" and (app.lan or self._local()):
                return self._login()
            if urlparse(self.path).path == "/api/keeper":   # lh-keeper, from inside an agent's run on this computer
                if self.client_address[0] not in ("127.0.0.1", "::1"):
                    return self._send(403, {"error": "Not allowed"})
                try:
                    body = self._body()
                except ValueError:
                    return self._send(400, {"error": "Bad request"})
                code, res = app.engine.keeper.handle(self.headers.get("X-Keeper-Ticket", ""), body)
                return self._send(code, res)
            # A custom header cannot be sent cross-site without permission, so other websites can't post here.
            if not self._allowed() or self.headers.get("X-Lighthouse") != "1":
                return self._send(403, {"error": "Not allowed"})
            try:
                body = self._body()
            except ValueError:
                return self._send(400, {"error": "Bad request"})
            path = urlparse(self.path).path
            s, e = app.store, app.engine

            if path == "/api/setup/account":
                acc = s.get("account")
                user = str(body.get("username", "")).strip()
                pw = str(body.get("password", ""))
                if acc and not (self._local() or s.session_ok(self._cookie("lh_session"))):
                    return self._send(403, {"error": "Sign in first."})
                if not re.fullmatch(r"[\w.@-]{3,40}", user):
                    return self._send(400, {"error": "Use 3 to 40 letters, numbers, dots or dashes for the username."})
                if len(pw) < 8:
                    return self._send(400, {"error": "Use at least 8 characters for the password."})
                s.set("account", {"username": user, **hash_password(pw)})
                s.drop_session()  # sign out everywhere else
                return self._send(200, {"ok": True}, extra={"Set-Cookie": self._new_session()})
            m = re.fullmatch(r"/api/selftest/(claude|codex)", path)
            if m:
                app.run_self_test(m.group(1))
                return self._send(200, {"ok": True})
            m = re.fullmatch(r"/api/usage/(claude|codex)", path)
            if m:
                app.check_usage(m.group(1))
                return self._send(200, {"ok": True})
            m = re.fullmatch(r"/api/vault/(secret|delete|reveal|grant|unlock|passphrase|lock)", path)
            if m:
                from .vault import VaultError
                v, what = app.vault, m.group(1)
                try:
                    if what == "secret":
                        sid = v.save_secret(body.get("name", ""), body.get("value") or None, body.get("username", ""),
                                            body.get("note", ""), body.get("id") or None, kind=str(body.get("type") or "password"),
                                            hosts=body.get("hosts") or [], expires=str(body.get("expires") or ""),
                                            totp_text=None if body.get("totp") is None else str(body["totp"]))
                        return self._send(200, {"id": sid})
                    if what == "delete":
                        v.delete_secret(str(body.get("id", "")))
                    elif what == "reveal":
                        value = v.reveal(str(body.get("id", "")))
                        app.store.vault_log(next((x["name"] for x in v.listing() if x["id"] == body.get("id")), "?"),
                                            "you", None, "shown to you")
                        return self._send(200, {"value": value})
                    elif what == "grant":
                        v.grant(str(body.get("id", "")), int(body.get("role_id") or 0), str(body.get("how", "")))
                    elif what == "unlock":
                        v.unlock(str(body.get("passphrase", "")))
                    elif what == "passphrase":
                        v.set_passphrase(str(body.get("passphrase", "")))
                    else:
                        v.lock_now()
                except VaultError as err:
                    return self._send(400, {"error": str(err)})
                return self._send(200, {"ok": True})
            if path == "/api/meeting":
                e.hold_meeting_later(force=True)
                return self._send(200, {"ok": True})
            if path == "/api/update/check":
                return self._send(200, app.updater.check())
            if path == "/api/update/cancel":
                app.updater.cancel(e)
                return self._send(200, {"ok": True})
            if path == "/api/update/apply":
                try:
                    app.updater.apply(e, s, force=bool(body.get("force")))
                except RuntimeError as err:
                    return self._send(400, {"error": str(err)})
                return self._send(200, {"ok": True, "status": app.updater.info.get("status")})
            if path == "/api/logout":
                s.drop_session(self._cookie("lh_session"))
                return self._send(200, {"ok": True}, extra={"Set-Cookie": "lh_session=; Path=/; Max-Age=0"})
            if path == "/api/settings":
                if "name_themes" in body or "name_customs" in body:
                    before = e.name_choice()
                    themes, custom = normalise(body.get("name_themes", before[0]), body.get("name_customs", before[1]))
                    s.set("name_themes", themes)
                    s.set("name_customs", custom)
                    if body.get("rename") and (themes, custom) != before or body.get("rename") == "always":
                        threading.Thread(target=e.rename_all, daemon=True).start()
                for key, lo, hi in (("max_attempts", 1, 10), ("task_minutes", 5, 240)):
                    if key in body:
                        try:
                            s.set(key, max(lo, min(hi, int(body[key]))))
                        except (TypeError, ValueError):
                            return self._send(400, {"error": "Use a whole number."})
                if "setup_notes" in body:
                    s.set("setup_notes", str(body["setup_notes"])[:8000])
                for key in ("phase_gate", "auto_merge_projects"):
                    if key in body:
                        s.set(key, bool(body[key]))
                if "meeting_on" in body:
                    s.set("meeting_on", bool(body["meeting_on"]))
                if "meeting_time" in body:
                    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(body["meeting_time"])):
                        return self._send(400, {"error": "Use a time like 08:30."})
                    s.set("meeting_time", body["meeting_time"])
                    if body["meeting_time"] > time.strftime("%H:%M"):
                        s.set("meeting_last_day", "")   # a later time today: still hold today's meeting
                if body.get("clear_rollback"):
                    s.set("rollback_note", "")
                if body.get("access_default") in ("autonomous", "cautious", "strict"):
                    s.set("access_default", body["access_default"])
                if re.fullmatch(r"[a-z]{3,20}", str(body.get("theme", ""))):
                    s.set("theme", body["theme"])
                if "done" in body:
                    s.set("setup_done", bool(body["done"]))
                    if body["done"] and body.get("rename") != "always":
                        threading.Thread(target=e.fill_profiles, daemon=True).start()
                return self._send(200, {"ok": True})
            if path == "/api/setup/team":
                if body.get("mode") == "lead":
                    for r in s.roles():
                        if not r["is_lead"] and not any(t["role_id"] == r["id"] for t in s.tasks()):
                            s.delete_role(r["id"])
                return self._send(200, {"ok": True})
            if path == "/api/agent-draft":
                from .names import draft_agent
                title = str(body.get("title", "")).strip()[:40]
                hint = str(body.get("job", "")).strip()[:300]
                if not title and not hint:
                    return self._send(400, {"error": "Type a job title first (or a few words about the job)."})
                d = draft_agent(title or hint[:40], hint)
                d["names"] = e.name_options(title or "Assistant", d["job"])
                return self._send(200, d)
            if path == "/api/suggest-name":
                title = str(body.get("title", "")).strip()[:40] or "Assistant"
                avoid = [str(x)[:40] for x in body.get("avoid", [])][:40]
                return self._send(200, {"names": e.name_options(title, str(body.get("job", ""))[:300],
                                                                exclude_id=body.get("id"), avoid=avoid)})
            if path == "/api/roles":
                err = check_role(body)
                if err:
                    return self._send(400, {"error": err})
                rid = body.get("id")
                if not body.get("name"):
                    body["name"] = e.name_for(body["title"], body["job"], exclude_id=rid)
                other = s.role_by_name(body["name"])
                if other and other["id"] != rid and other["name"].lower() == body["name"].lower():
                    return self._send(400, {"error": "Another agent already has that name."})
                before = s.role(rid) if rid else None
                if not rid and body.get("profile"):   # a drafted profile: use the agent's real name in it
                    body["profile"] = str(body["profile"])[:8000].replace("## Who they are", f"## Who {body['name']} is")
                new_id = s.save_role(body, rid)
                if before and before["name"] != body["name"] and before["profile"]:
                    # keep the profile, with the new name in it
                    s.save_role({"profile": before["profile"].replace(before["name"], body["name"])}, rid)
                if not s.role(new_id)["profile"].strip():
                    e.profile_later(new_id)
                if not before or before["name"] != body["name"]:
                    e.find_picture(new_id)
                return self._send(200, {"id": new_id})
            m = re.fullmatch(r"/api/roles/(\d+)/models", path)
            if m and s.role(int(m.group(1))):
                vals = {}
                if body.get("provider") in (*CLI_NAMES, "auto"):
                    vals["provider"] = body["provider"]
                for k in ("model", "backup_model"):
                    if k in body:
                        vals[k] = re.sub(r"[^\w.:\-\[\]]", "", str(body[k]))[:60]
                s.save_role(vals, int(m.group(1)))
                return self._send(200, {"ok": True})
            m = re.fullmatch(r"/api/roles/(\d+)/picture", path)
            if m and s.role(int(m.group(1))):
                import base64
                from . import avatars
                rid = int(m.group(1))
                action = body.get("action")
                if action == "find":
                    s.save_role({"avatar": ""}, rid)
                    e.find_picture(rid)
                elif action == "url":
                    try:
                        data, ext = avatars.from_link(str(body.get("url", "")).strip())
                    except ValueError as err:
                        return self._send(400, {"error": str(err)})
                    avatars.save(app.home, rid, data, ext)
                    s.save_role({"avatar": "link", "avatar_v": time.time()}, rid)
                elif action == "initials":
                    avatars.clear(app.home, rid)
                    s.save_role({"avatar": "", "avatar_v": time.time()}, rid)
                elif action == "upload":
                    m2 = re.fullmatch(r"data:(image/(?:png|jpeg|webp|gif));base64,(.+)", str(body.get("data", "")), re.S)
                    if not m2:
                        return self._send(400, {"error": "Use a PNG, JPG, WebP or GIF picture."})
                    data = base64.b64decode(m2.group(2))
                    if len(data) > avatars.MAX_BYTES:
                        return self._send(400, {"error": "That picture is too big (1.5 MB at most)."})
                    avatars.save(app.home, rid, data, avatars.EXTS[m2.group(1)])
                    s.save_role({"avatar": "upload", "avatar_v": time.time()}, rid)
                else:
                    return self._send(400, {"error": "Unknown action"})
                return self._send(200, {"ok": True})
            m = re.fullmatch(r"/api/roles/(\d+)/(profile|skill|skill-delete)", path)
            if m:
                role = s.role(int(m.group(1)))
                if not role:
                    return self._send(404, {"error": "No such agent"})
                what = m.group(2)
                if what == "profile":
                    if body.get("rewrite"):
                        e.write_profile(role["id"])
                    else:
                        s.save_role({k: str(body[k])[:8000] for k in ("profile", "extra") if k in body}, role["id"])
                    r = s.role(role["id"])
                    return self._send(200, {"profile": r["profile"], "extra": r["extra"]})
                if what == "skill":
                    name, content = str(body.get("name", "")).strip(), str(body.get("content", ""))
                    if not name or not content.strip():
                        return self._send(400, {"error": "Give the skill a name and write what to do."})
                    if len(content) > 50000:
                        return self._send(400, {"error": "That skill is too long."})
                    return self._send(200, {"name": e.save_skill(role, name, content, body.get("old"))})
                e.delete_skill(role, str(body.get("name", "")))
                return self._send(200, {"ok": True})
            m = re.fullmatch(r"/api/roles/(\d+)/delete", path)
            if m:
                rid = int(m.group(1))
                if rid in e.busy:
                    return self._send(400, {"error": "That role is working. Cancel its task first."})
                s.delete_role(rid)
                return self._send(200, {"ok": True})
            if path == "/api/tasks":
                title = str(body.get("title", "")).strip()
                project = body.get("kind") == "project"
                role = s.lead() if project or not body.get("role_id") else s.role(int(body.get("role_id") or 0))
                role = role or s.lead()
                if not title or not role:
                    return self._send(400, {"error": "Give it a title. There must be at least one agent."})
                parent = None
                if body.get("project_id"):   # a task added to a project (for example one in Maintenance)
                    proj = s.task(int(body["project_id"] or 0))
                    if not proj or proj["kind"] != "project" or proj["status"] in ("closed", "cancelled"):
                        return self._send(400, {"error": "That project is closed."})
                    parent = proj["id"]
                tid = s.add_task(title[:200], str(body.get("details", ""))[:20000], role["id"], parent_id=parent,
                                 kind="project" if project else "work",
                                 payload={"stage": "scoping"} if project else {"project": parent} if parent else {})
                s.log(tid, "you", "Created")
                if parent:
                    s.log(parent, "handoff", f"You added \"{title[:200]}\" for {role['name']} (task #{tid})")
                return self._send(200, {"id": tid})
            m = re.fullmatch(r"/api/projects/(\d+)/(takeover|resume|change|cancel|close|maintenance)", path)
            if m:
                pid, action = int(m.group(1)), m.group(2)
                proj = s.task(pid)
                if not proj or proj["kind"] != "project":
                    return self._send(404, {"error": "No such project"})
                if action == "takeover":
                    ok = e.takeover(pid, str(body.get("reason", ""))[:1000])
                elif action == "resume":
                    ok = e.resume(pid)
                elif action == "change":
                    note = str(body.get("note", "")).strip()[:4000]
                    title = body.get("title")
                    details = body.get("details")
                    if not note and title is None and details is None:
                        return self._send(400, {"error": "Write the new directions, or change the description."})
                    ok = e.change_project(pid, note, None if title is None else str(title)[:200],
                                          None if details is None else str(details)[:20000])
                elif action == "cancel":
                    ok = e.cancel_project(pid, str(body.get("reason", "")).strip()[:500] or "You cancelled it.")
                else:
                    ok = e.set_project_state(pid, "closed" if action == "close" else "maintenance")
                return self._send(200 if ok else 400, {"ok": ok, **({} if ok else {"error": "That can't be done right now."})})
            m = re.fullmatch(r"/api/tasks/(\d+)/(chat|change)", path)
            if m:
                tid, action = int(m.group(1)), m.group(2)
                if action == "chat":
                    ok = e.chat(tid, str(body.get("text", "")))
                else:
                    ok = e.change_task(tid, str(body.get("title", "")), str(body.get("details", ""))[:20000])
                return self._send(200 if ok else 400, {"ok": ok, **({} if ok else {"error": "That can't be done for this task."})})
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
                    try:
                        ok = e.answer(tid, bool(body.get("approve")), str(body.get("note", ""))[:5000],
                                      choice=str(body.get("choice", ""))[:20])
                    except ValueError as err:
                        return self._send(400, {"error": str(err)})
                    return self._send(200 if ok else 400, {"ok": ok})
                (e.cancel if action == "cancel" else e.retry)(tid)
                return self._send(200, {"ok": True})
            self._send(404, {"error": "Not found"})

    return Handler


def check_role(b):
    b["title"] = str(b.get("title", "")).strip()[:40]
    b["name"] = str(b.get("name", "")).strip()[:40]
    if not b["title"]:
        return "Give the role a job title, like Researcher."
    b["review"] = 1 if b.get("review") else 0
    b.pop("is_lead", None)
    b["provider"] = b.get("provider") or "auto"
    if b["provider"] not in (*CLI_NAMES, "auto"):
        return "The AI must be auto, claude or codex."
    b["access"] = {"full": "autonomous", "safe": "cautious"}.get(b.get("access"), b.get("access") or "inherit")
    if b["access"] not in ("inherit", "autonomous", "cautious", "strict"):
        return "Access must be inherit, autonomous, cautious or strict."
    try:
        b["budget"] = max(0.0, float(b.get("budget") or 0))
    except ValueError:
        return "The budget must be a number."
    b["model"] = re.sub(r"[^\w.:\-\[\]]", "", str(b.get("model", "")))[:60]
    b["backup_model"] = re.sub(r"[^\w.:\-\[\]]", "", str(b.get("backup_model", "")))[:60]
    b["job"] = str(b.get("job", ""))[:300]
    if "id" in b:
        b["id"] = int(b["id"]) if b["id"] else None
    return None


def serve(port=7788, lan=False):
    home = home_dir()
    app = App(home, lan)
    app.engine.start()
    app.updater.background()
    from .updater import confirm_started
    confirm_started(home, app.store)
    host = "0.0.0.0" if lan else "127.0.0.1"
    httpd = ThreadingHTTPServer((host, port), make_handler(app))
    httpd.daemon_threads = True
    app.engine.keeper.url = f"http://127.0.0.1:{port}/api/keeper"
    print(f"Lighthouse {VERSION} is running: http://127.0.0.1:{port}", flush=True)
    if lan:
        print(f"From other devices: http://{lan_ip()}:{port}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
