"""The Dungeon Keeper: Lighthouse's vault for passwords, tokens and keys.

It is part of Lighthouse, not an AI. Secrets are stored encrypted (AES-256 with OpenSSL, plus an HMAC so tampering
is noticed). Agents never see a value: they ask the Keeper for a secret by name, the Keeper checks who may use it
(or asks you), and the value is handed to the agent's commands as an environment variable for that one run. Any
place the value shows up in what the agent writes is blanked out afterwards.

Unlocking: by default a key file next to the vault unlocks it when Lighthouse starts, so agents can work while
you're away. With a passphrase instead, the vault stays locked after every restart until you unlock it.
"""

import hashlib
import hmac
import json
import os
import re
import secrets
import subprocess
import threading
import time

KEEPER = "Dungeon Keeper"
ENV_PREFIX = "LH_V_"   # no "KEY", "SECRET" or "TOKEN" in the name, so Codex passes it on to commands


class VaultError(Exception):
    pass


def env_name(name):
    return ENV_PREFIX + (re.sub(r"[^A-Z0-9]+", "_", name.upper()).strip("_") or "ITEM")


def _openssl(args, data, password):
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LH_PASS": password}
    p = subprocess.run(["openssl", "enc", *args, "-aes-256-cbc", "-pbkdf2", "-iter", "200000", "-pass", "env:LH_PASS"],
                       input=data, capture_output=True, env=env, timeout=30)
    if p.returncode != 0:
        raise VaultError("Could not open the vault (wrong passphrase?)")
    return p.stdout


def _mac(password, blob):
    return hmac.new(hashlib.sha256(b"lighthouse-vault-mac:" + password.encode()).digest(), blob, "sha256").hexdigest()


class Vault:
    def __init__(self, home):
        self.home = home
        self.path = os.path.join(home, "vault.enc")
        self.keyfile = os.path.join(home, "vault.key")
        self.lock = threading.RLock()
        self.password = None
        self.data = None
        if not os.path.exists(self.path):
            self._create_auto()
        elif os.path.exists(self.keyfile):
            try:
                self.unlock(open(self.keyfile).read().strip())
            except VaultError:
                pass

    # Storage
    def _create_auto(self):
        key = secrets.token_hex(32)
        with open(os.open(self.keyfile, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            f.write(key)
        self.password = key
        self.data = {"secrets": {}, "grants": {}}
        self._save()

    def _save(self):
        blob = _openssl(["-e"], json.dumps(self.data).encode(), self.password)
        tmp = self.path + ".tmp"
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            json.dump({"v": 1, "mac": _mac(self.password, blob), "blob": blob.hex()}, f)
        os.replace(tmp, self.path)

    def unlock(self, password):
        with self.lock:
            with open(self.path) as f:
                box = json.load(f)
            blob = bytes.fromhex(box["blob"])
            if not hmac.compare_digest(_mac(password, blob), box["mac"]):
                raise VaultError("That passphrase is not right.")
            self.data = json.loads(_openssl(["-d"], blob, password))
            self.password = password

    @property
    def locked(self):
        return self.data is None

    @property
    def mode(self):
        return "auto" if os.path.exists(self.keyfile) else "passphrase"

    def set_passphrase(self, passphrase):
        """Switch to a passphrase (or back to auto-unlock with an empty one). Re-encrypts everything."""
        with self.lock:
            self._need_open()
            if passphrase:
                if len(passphrase) < 10:
                    raise VaultError("Use at least 10 characters for the vault passphrase.")
                self.password = passphrase
                self._save()
                if os.path.exists(self.keyfile):
                    os.remove(self.keyfile)
            else:
                key = secrets.token_hex(32)
                self.password = key
                self._save()
                with open(os.open(self.keyfile, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
                    f.write(key)

    def lock_now(self):
        if self.mode == "passphrase":
            self.data, self.password = None, None

    def _need_open(self):
        if self.locked:
            raise VaultError(f"The vault is locked. Unlock it in Settings › Vault so the {KEEPER} can hand out secrets.")

    # Secrets
    def listing(self):
        """Everything except the values."""
        if self.locked:
            return []
        out = []
        for sid, s in sorted(self.data["secrets"].items(), key=lambda kv: kv[1]["name"].lower()):
            out.append({"id": sid, "name": s["name"], "username": s.get("username", ""), "note": s.get("note", ""),
                        "env": env_name(s["name"]), "updated": s.get("updated", 0),
                        "grants": self.data["grants"].get(sid, {})})
        return out

    def save_secret(self, name, secret_value=None, username="", note="", sid=None):
        with self.lock:
            self._need_open()
            name = str(name).strip()[:60]
            if not name:
                raise VaultError("Give the secret a name, like NAS admin.")
            for other_id, s in self.data["secrets"].items():
                if s["name"].lower() == name.lower() and other_id != sid:
                    raise VaultError("There is already a secret with that name.")
            if sid and sid not in self.data["secrets"]:
                raise VaultError("No such secret.")
            entry = self.data["secrets"].get(sid) or {"created": time.time()}
            if not sid and not secret_value:
                raise VaultError("Type the password, token or key to keep.")
            sid = sid or secrets.token_hex(6)
            entry.update(name=name, username=str(username)[:200], note=str(note)[:500], updated=time.time())
            if secret_value:
                entry["value"] = str(secret_value)[:10000]
            self.data["secrets"][sid] = entry
            self._save()
            return sid

    def delete_secret(self, sid):
        with self.lock:
            self._need_open()
            self.data["secrets"].pop(sid, None)
            self.data["grants"].pop(sid, None)
            self._save()

    def reveal(self, sid):
        with self.lock:
            self._need_open()
            s = self.data["secrets"].get(sid)
            if not s:
                raise VaultError("No such secret.")
            return s["value"]

    def grant(self, sid, role_id, how):
        """how: "always", "ask", or "" (no access)."""
        with self.lock:
            self._need_open()
            if sid not in self.data["secrets"]:
                raise VaultError("No such secret.")
            g = self.data["grants"].setdefault(sid, {})
            if how in ("always", "ask"):
                g[str(role_id)] = how
            else:
                g.pop(str(role_id), None)
            self._save()

    def find(self, name):
        if self.locked:
            return None, None
        for sid, s in self.data["secrets"].items():
            if s["name"].lower() == str(name).strip().lower() or env_name(s["name"]) == str(name).strip().upper():
                return sid, s
        return None, None

    def access(self, sid, role_id):
        return (self.data or {}).get("grants", {}).get(sid, {}).get(str(role_id), "")

    def env_for(self, sids):
        """The environment variables that hand these secrets to an agent's commands."""
        env = {}
        for sid in sids:
            s = (self.data or {}).get("secrets", {}).get(sid)
            if s:
                env[env_name(s["name"])] = s["value"]
                if s.get("username"):
                    env[env_name(s["name"]) + "_USER"] = s["username"]
        return env

    def values(self, sids=None):
        if self.locked:
            return []
        return [(s["name"], s["value"]) for sid, s in self.data["secrets"].items()
                if (sids is None or sid in sids) and len(s.get("value", "")) >= 4]


def scrub(text, pairs):
    """Blanks out any secret value that appears in text."""
    if not text or not pairs:
        return text
    for name, value in sorted(pairs, key=lambda p: -len(p[1])):
        if value in text:
            text = text.replace(value, f"[secret: {name}]")
    return text
