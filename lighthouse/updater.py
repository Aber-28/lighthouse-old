"""Updates from GitHub: check for a newer version, download it, and restart Lighthouse."""

import os
import re
import subprocess
import sys
import threading
import time

from . import VERSION

REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHECK_EVERY = 6 * 3600


def _git(*args, timeout=60):
    p = subprocess.run(["git", "-C", REPO_DIR, *args], capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout).strip()[-300:] or "git failed")
    return p.stdout.strip()


class Updater:
    def __init__(self):
        self.info = {"available": False, "current": VERSION, "latest": VERSION, "changes": [], "checked": 0,
                     "error": "", "status": "idle"}
        self.lock = threading.Lock()

    def can_update(self):
        return os.path.isdir(os.path.join(REPO_DIR, ".git"))

    def check(self):
        with self.lock:
            if not self.can_update():
                self.info.update(error="This copy wasn't installed with the installer, so it can't update itself.",
                                 checked=time.time())
                return self.info
            try:
                branch = _git("rev-parse", "--abbrev-ref", "HEAD") or "main"
                _git("fetch", "--quiet", "origin", branch, timeout=60)
                behind = int(_git("rev-list", "--count", f"HEAD..origin/{branch}") or 0)
                latest = VERSION
                m = re.search(r'VERSION = "([^"]+)"', _git("show", f"origin/{branch}:lighthouse/__init__.py"))
                if m:
                    latest = m.group(1)
                changes = [c.split("\n")[0] for c in _git("log", "--format=%s", "-n", "12",
                                                          f"HEAD..origin/{branch}").splitlines() if c.strip()]
                self.info.update(available=behind > 0, latest=latest, changes=changes, checked=time.time(),
                                 error="", behind=behind)
            except (RuntimeError, OSError, subprocess.TimeoutExpired) as e:
                self.info.update(error=f"Couldn't reach GitHub: {e}", checked=time.time())
            return self.info

    def background(self):
        def loop():
            time.sleep(60)
            while True:
                if self.can_update():
                    self.check()
                time.sleep(CHECK_EVERY)
        threading.Thread(target=loop, daemon=True).start()

    def apply(self, engine, store=None, force=False):
        """Install the new version safely. If agents are working, no new tasks start, and the update waits for
        the running ones to finish (unless forced). Your data is backed up first."""
        if not self.can_update():
            raise RuntimeError("This copy can't update itself.")
        if self.info.get("status") in ("downloading", "restarting"):
            return
        engine.paused = "update"
        if engine.busy and not force:
            self.info["status"] = "waiting"
            self.info["waiting_for"] = len(engine.busy)
            if not getattr(self, "_waiter", None):
                self._waiter = threading.Thread(target=self._wait_then_apply, args=(engine, store), daemon=True)
                self._waiter.start()
            return
        self._install(engine, store)

    def _wait_then_apply(self, engine, store):
        while engine.busy and self.info.get("status") == "waiting":
            self.info["waiting_for"] = len(engine.busy)
            time.sleep(2)
        self._waiter = None
        if self.info.get("status") == "waiting":
            try:
                self._install(engine, store)
            except RuntimeError as e:
                self.info.update(status="idle", error=str(e))
                engine.paused = ""

    def cancel(self, engine):
        if self.info.get("status") == "waiting":
            self.info["status"] = "idle"
            engine.paused = ""

    def _install(self, engine, store):
        with self.lock:
            self.info["status"] = "downloading"
            if store is not None:
                backup_db(store)
            try:
                before = _git("rev-parse", "HEAD")
                _git("pull", "--ff-only", "--quiet", timeout=180)
                if store is not None:   # lets the starter go back to this version if the new one won't start
                    mark_update(os.path.dirname(store.path), before, VERSION)
            except (RuntimeError, subprocess.TimeoutExpired) as e:
                self.info["status"] = "idle"
                engine.paused = ""
                raise RuntimeError(f"The download failed, nothing was changed: {e}")
            self.info["status"] = "restarting"
        for tid, proc in list(engine.procs.items()):
            try:
                os.killpg(proc.pid, 9)
            except OSError:
                pass
        threading.Thread(target=restart, daemon=True).start()


def mark_update(home, before, version):
    import json
    with open(os.path.join(home, "update.json"), "w") as f:
        json.dump({"from": before, "from_version": version, "starts": 0, "at": time.time()}, f)


def confirm_started(home, store, after=30):
    """Called once Lighthouse is up: after it has run fine for a while, the update counts as good."""
    import json

    def check():
        time.sleep(after)
        path = os.path.join(home, "update.json")
        if os.path.exists(path):
            os.remove(path)
        rb = os.path.join(home, "rolled-back.json")
        if os.path.exists(rb):
            try:
                with open(rb) as f:
                    info = json.load(f)
                store.set("rollback_note", f"An update didn't start properly, so Lighthouse went back to version "
                                           f"{info.get('from_version', 'before')}. Your data is safe.")
            except (OSError, ValueError):
                pass
            os.remove(rb)
    threading.Thread(target=check, daemon=True).start()


def backup_db(store, keep=5):
    """Guardrail: a copy of the database before every update (the newest few are kept)."""
    import sqlite3
    home = os.path.dirname(store.path)
    folder = os.path.join(home, "backups")
    os.makedirs(folder, exist_ok=True)
    dest = os.path.join(folder, time.strftime(f"lighthouse-{VERSION}-%Y%m%d-%H%M%S.db"))
    with store.lock:
        target = sqlite3.connect(dest)
        store.db.backup(target)
        target.close()
    old = sorted(f for f in os.listdir(folder) if f.endswith(".db"))
    for f in old[:-keep]:
        os.remove(os.path.join(folder, f))
    return dest


def restart():
    time.sleep(1.0)  # let the answer reach the browser first
    if os.environ.get("INVOCATION_ID"):  # running as the systemd service
        subprocess.Popen(["systemctl", "--user", "restart", "lighthouse"], start_new_session=True)
        return
    os.execv(sys.executable, [sys.executable, *sys.argv])
