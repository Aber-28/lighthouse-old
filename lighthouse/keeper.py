"""The Dungeon Keeper at work: it runs commands that need a secret, so agents never hold the value.

An agent's run gets a one-time ticket (LH_KEEPER_TICKET) and the `lh-keeper` helper on its PATH. The helper sends
the Keeper the secret's name and the command. The Keeper checks, in this order:

1. the ticket belongs to a run that is still going;
2. this agent may use this secret now (always allowed, or you allowed it for this task);
3. the command is aimed at one of the secret's hosts, if the secret has any;
4. the command isn't one that would just print the value (echo, cat, base64 and so on).

Then it fills the value in, runs the command (no shell, unless the agent asks for one by name), and blanks the
value out of the output, plain or encoded, before the agent sees it. Every use is written to the vault log.
"""

import os
import re
import secrets
import shutil
import subprocess
import tempfile
import time

from .vault import TYPES, scrub, totp

TOOLS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tools")
PLACEHOLDER = re.compile(r"\{(SECRET|USER|TOTP|KEYFILE|HOST)\}")
PRINTERS = {"echo", "printf", "printenv", "env", "cat", "tac", "tee", "base64", "base32", "basenc", "xxd", "od",
            "hexdump", "rev", "strings", "head", "tail", "less", "more", "nl", "fold"}
MAX_OUTPUT = 100_000


def mentions(text, host):
    """True if the command names this host (nas.local, but not nas.local.evil.com; 192.168.1.1, but not .10)."""
    return re.search(r"(?<![\w.-])" + re.escape(host) + r"(?![\w-]|\.\w)", text.lower()) is not None


class Keeper:
    def __init__(self, engine):
        self.engine = engine
        self.tickets = {}   # ticket -> {"task": id, "role": id}
        self.url = ""

    # Tickets: one per run, only valid while that run is going
    def env_for_run(self, role, task):
        if not self.url or not self.engine.vault:
            return {}
        self.revoke(task["id"])
        ticket = secrets.token_urlsafe(24)
        self.tickets[ticket] = {"task": task["id"], "role": role["id"], "at": time.time()}
        return {"LH_KEEPER_URL": self.url, "LH_KEEPER_TICKET": ticket,
                "PATH": TOOLS_DIR + os.pathsep + os.environ.get("PATH", "/usr/bin:/bin")}

    def revoke(self, task_id):
        for t in [t for t, v in self.tickets.items() if v["task"] == task_id]:
            self.tickets.pop(t, None)

    # A request from lh-keeper
    def handle(self, ticket, body):
        e, v, store = self.engine, self.engine.vault, self.engine.store
        run = self.tickets.get(ticket or "")
        task = store.task(run["task"]) if run else None
        if not run or not task or task["status"] != "running":
            return 403, {"error": "This ticket isn't valid (the task isn't running)."}
        role = store.role(run["role"])
        if not role or v is None:
            return 403, {"error": "The Dungeon Keeper can't help with this run."}
        if v.locked:
            return 423, {"error": "The vault is locked. Say you need it (status needs-you) so the person can unlock it."}
        action = body.get("action")
        allowed = set(e.secrets_for(role, task))
        if action == "list":
            mine = [self._about(x) for x in v.listing() if x["id"] in allowed]
            ask = [self._about(x) for x in v.listing() if x["id"] not in allowed and v.access(x["id"], role["id"])]
            return 200, {"ready": mine, "ask_for": ask}
        name = str(body.get("name", ""))[:60]
        sid, secret = v.find(name)
        if not secret:
            return 404, {"error": f"There is no secret called \"{name}\". Run `lh-keeper list` to see what you can use."}
        if sid not in allowed:
            store.vault_log(secret["name"], role["name"], task["id"], "refused (not allowed)")
            return 403, {"error": f"You may not use \"{secret['name']}\" yet. Ask for it with a lighthouse-secret block "
                                  "and finish your turn; the person decides."}
        if action == "code":
            seed = secret.get("totp") or (secret["value"] if secret.get("type") == "totp" else "")
            if not seed:
                return 400, {"error": f"\"{secret['name']}\" has no two-factor seed."}
            store.vault_log(secret["name"], role["name"], task["id"], "two-factor code")
            store.log(task["id"], "keeper", f"The Dungeon Keeper gave {role['name']} a two-factor code for {secret['name']}")
            return 200, {"output": totp(seed), "code": 0}
        if action != "run":
            return 400, {"error": "Use: lh-keeper list | run | code"}
        return self._run(task, role, secret, body)

    @staticmethod
    def _about(x):
        return {"name": x["name"], "type": TYPES.get(x["type"], x["type"]), "username": bool(x["username"]),
                "hosts": x["hosts"], "two_factor": x["has_totp"] or x["type"] == "totp", "note": x["note"]}

    def _run(self, task, role, secret, body):
        store, v = self.engine.store, self.engine.vault
        argv = body.get("argv")
        if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv) or len(argv) > 200:
            return 400, {"error": "Give the command after --, for example: lh-keeper run \"NAS admin\" -- ssh {USER}@nas.local uptime"}
        use_stdin, env_var = bool(body.get("stdin")), str(body.get("env") or "")
        if env_var and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", env_var):
            return 400, {"error": "--env needs a plain variable name, like PGPASSWORD."}
        joined = " ".join(argv)
        if not PLACEHOLDER.search(joined) and not use_stdin and not env_var:
            return 400, {"error": "Say where the secret goes: {SECRET}, {USER}, {TOTP}, {KEYFILE} or {HOST} in the "
                                  "command, or --stdin, or --env NAME."}
        prog = os.path.basename(argv[0])
        if prog in PRINTERS:
            store.vault_log(secret["name"], role["name"], task["id"], f"refused ({prog})")
            return 403, {"error": f"The Dungeon Keeper won't run {prog} with a secret: it would only print it."}
        hosts = secret.get("hosts") or []
        if hosts and "{HOST}" not in joined and not any(mentions(joined, h) for h in hosts):
            store.vault_log(secret["name"], role["name"], task["id"], "refused (wrong host)")
            return 403, {"error": f"\"{secret['name']}\" may only be used with: {', '.join(hosts)}."}
        seed = secret.get("totp") or (secret["value"] if secret.get("type") == "totp" else "")
        if "{TOTP}" in joined and not seed:
            return 400, {"error": f"\"{secret['name']}\" has no two-factor seed."}
        tmp = tempfile.mkdtemp(prefix="keeper-", dir=self._tmp_root())
        try:
            keyfile = ""
            if "{KEYFILE}" in joined:
                keyfile = os.path.join(tmp, "key")
                with open(os.open(keyfile, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
                    f.write(secret["value"].rstrip("\n") + "\n")
            fill = {"SECRET": secret["value"], "USER": secret.get("username", ""), "KEYFILE": keyfile,
                    "HOST": hosts[0] if hosts else "", "TOTP": totp(seed) if seed else ""}
            real = [PLACEHOLDER.sub(lambda m: fill[m.group(1)], a) for a in argv]
            env = self._clean_env()
            if env_var:
                env[env_var] = secret["value"]
            timeout = max(5, min(1800, int(body.get("timeout") or 300)))
            store.log(task["id"], "keeper", f"The Dungeon Keeper ran {prog} with {secret['name']}")
            store.vault_log(secret["name"], role["name"], task["id"], f"used ({prog})")
            try:
                p = subprocess.run(real, cwd=self.engine.workspace(role), env=env, capture_output=True,
                                   input=(secret["value"] + "\n").encode() if use_stdin else None, timeout=timeout)
                out, code = (p.stdout + p.stderr).decode(errors="replace"), p.returncode
            except FileNotFoundError:
                out, code = f"{prog}: command not found", 127
            except subprocess.TimeoutExpired:
                out, code = f"Stopped after {timeout} seconds.", 124
            pairs = v.values() + ([(secret["name"], fill["TOTP"])] if fill["TOTP"] else [])
            out = scrub(out, pairs)
            if len(out) > MAX_OUTPUT:
                out = out[:MAX_OUTPUT] + "\n[cut short]"
            return 200, {"output": out, "code": code}
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def _tmp_root(self):
        d = os.path.join(self.engine.home, "keeper-tmp")
        os.makedirs(d, mode=0o700, exist_ok=True)
        return d

    @staticmethod
    def _clean_env():
        from .providers import clean_env
        env = clean_env()
        for k in list(env):
            if k.startswith("LH_KEEPER") or k.startswith("LIGHTHOUSE"):
                env.pop(k)
        return env
