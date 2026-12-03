"""The Dungeon Keeper: Lighthouse's vault for passwords, tokens, keys and two-factor codes.

It is part of Lighthouse, not an AI. Secrets are stored encrypted (AES-256 with OpenSSL, plus an HMAC so tampering
is noticed). Agents never hold a value. When an agent needs one, it asks the Keeper to run a command for it
(the `lh-keeper` helper). The Keeper checks that this agent may use the secret right now (or asks you), that the
command is aimed at one of the secret's hosts, then runs the command itself with the value filled in, and blanks
the value out of the output before the agent sees it.

What this protects against, honestly: secrets leaking into AI conversations, logs, notes and skills, and an agent
using a secret it wasn't given or against a machine it wasn't meant for. What it can't fully stop: agents run as
the same Linux user as Lighthouse, so a determined, misbehaving agent could still read Lighthouse's own files.
For that, run the agents as a separate user (see the README).

Unlocking: by default a key file next to the vault unlocks it when Lighthouse starts, so agents can work while
you're away. With a passphrase instead, the vault stays locked after every restart until you unlock it.
"""

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import subprocess
import threading
import time
import urllib.parse

KEEPER = "Dungeon Keeper"
ENV_PREFIX = "LH_V_"   # no "KEY", "SECRET" or "TOKEN" in the name, so Codex passes it on to commands


TYPES = {"password": "Password", "token": "Token", "ssh_key": "SSH key", "totp": "Two-factor (TOTP)", "note": "Secure note"}


class VaultError(Exception):
    pass


def totp_seed(text):
    """A two-factor seed from what you paste: the base32 code, or the whole otpauth:// link from a QR code."""
    text = (text or "").strip()
    if text.lower().startswith("otpauth://"):
        text = (urllib.parse.parse_qs(urllib.parse.urlparse(text).query).get("secret") or [""])[0]
    seed = re.sub(r"[\s-]", "", text).upper().rstrip("=")
    try:
        if not seed or len(base64.b32decode(seed + "=" * (-len(seed) % 8))) < 10:
            raise ValueError
    except ValueError:
        raise VaultError("That doesn't look like a two-factor seed. Paste the code shown under the QR code "
                         "(letters A-Z and digits 2-7), or the otpauth:// link.")
    return seed


def totp(seed, at=None, digits=6, step=30):
    """The current two-factor code (RFC 6238, the same as an authenticator app)."""
    key = base64.b32decode(seed + "=" * (-len(seed) % 8))
    counter = int((time.time() if at is None else at) // step)
    h = hmac.new(key, counter.to_bytes(8, "big"), "sha1").digest()
    o = h[-1] & 0x0F
    return str((int.from_bytes(h[o:o + 4], "big") & 0x7FFFFFFF) % 10 ** digits).zfill(digits)


def clean_hosts(hosts):
    if isinstance(hosts, str):
        hosts = re.split(r"[\s,]+", hosts)
    out = []
    for h in hosts or []:
        h = re.sub(r"^[a-z]+://", "", str(h).strip(), flags=re.I).split("/")[0].strip().lower()
        if h and re.fullmatch(r"[a-z0-9.:\[\]_-]{1,253}", h) and h not in out:
            out.append(h)
    return out[:10]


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
            out.append({"id": sid, "name": s["name"], "type": s.get("type", "password"), "username": s.get("username", ""),
                        "note": s.get("note", ""), "hosts": s.get("hosts", []), "expires": s.get("expires", ""),
                        "days_left": days_left(s.get("expires", "")), "has_totp": bool(s.get("totp")),
                        "updated": s.get("updated", 0), "grants": self.data["grants"].get(sid, {})})
        return out

    def save_secret(self, name, secret_value=None, username="", note="", sid=None, kind="password", hosts=(),
                    expires="", totp_text=None):
        with self.lock:
            self._need_open()
            name = str(name).strip()[:60]
            if not name:
                raise VaultError("Give the secret a name, like NAS admin.")
            if kind not in TYPES:
                raise VaultError("Pick what kind of secret it is.")
            for other_id, s in self.data["secrets"].items():
                if s["name"].lower() == name.lower() and other_id != sid:
                    raise VaultError("There is already a secret with that name.")
            if sid and sid not in self.data["secrets"]:
                raise VaultError("No such secret.")
            expires = str(expires or "").strip()
            if expires and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", expires):
                raise VaultError("Use a date like 2027-03-31 for when it expires.")
            entry = self.data["secrets"].get(sid) or {"created": time.time()}
            if not sid and not secret_value:
                raise VaultError("Type the " + {"token": "token", "ssh_key": "private key", "totp": "two-factor seed",
                                                "note": "note"}.get(kind, "password") + " to keep.")
            if secret_value and kind == "totp":
                secret_value = totp_seed(secret_value)
            if secret_value and kind == "ssh_key" and "PRIVATE KEY" not in secret_value:
                raise VaultError("Paste the whole private key, including the BEGIN and END lines.")
            sid = sid or secrets.token_hex(6)
            entry.update(name=name, type=kind, username=str(username)[:200], note=str(note)[:500],
                         hosts=clean_hosts(hosts), expires=expires, updated=time.time())
            if secret_value:
                entry["value"] = str(secret_value)[:20000]
            if totp_text is not None:   # an extra two-factor seed for a password login ("" removes it)
                if totp_text.strip():
                    entry["totp"] = totp_seed(totp_text)
                else:
                    entry.pop("totp", None)
            self.data["secrets"][sid] = entry
            self._save()
            return sid

    def secret(self, sid):
        return (self.data or {}).get("secrets", {}).get(sid)

    def expiring(self, within=14):
        """Secrets that expire soon (or already have): [(name, days left)]."""
        out = []
        for s in (self.data or {}).get("secrets", {}).values():
            d = days_left(s.get("expires", ""))
            if d is not None and d <= within:
                out.append((s["name"], d))
        return sorted(out, key=lambda x: x[1])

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

    def values(self, sids=None):
        if self.locked:
            return []
        out = []
        for sid, s in self.data["secrets"].items():
            if sids is None or sid in sids:
                out += [(s["name"], v) for v in (s.get("value", ""), s.get("totp", "")) if len(v) >= 4]
        return out


def days_left(expires):
    if not expires:
        return None
    try:
        end = time.mktime(time.strptime(expires, "%Y-%m-%d"))
    except ValueError:
        return None
    return int((end - time.time()) // 86400) + 1


def _forms(value):
    """A secret as it is, and as it looks when encoded (so encoding it doesn't sneak it past the blanking)."""
    raw = value.encode()
    forms = {value, value.strip(), urllib.parse.quote(value, safe=""), raw.hex(),
             base64.b64encode(raw).decode().rstrip("="), base64.urlsafe_b64encode(raw).decode().rstrip("=")}
    for line in value.splitlines():   # each line of a key or note on its own
        if len(line.strip()) >= 16:
            forms.add(line.strip())
    return [f for f in forms if len(f) >= 4]


def scrub(text, pairs):
    """Blanks out any secret value that appears in text, plain or encoded."""
    if not text or not pairs:
        return text
    found = []
    for name, value in pairs:
        found += [(f, name) for f in _forms(value)]
    for form, name in sorted(found, key=lambda p: -len(p[0])):
        if form in text:
            text = text.replace(form, f"[secret: {name}]")
    return text
