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

    def apply(self, engine):
        """Download the new version, stop running agents (their tasks restart afterwards) and restart."""
        with self.lock:
            if not self.can_update():
                raise RuntimeError("This copy can't update itself.")
            self.info["status"] = "downloading"
            try:
                _git("pull", "--ff-only", "--quiet", timeout=180)
            except (RuntimeError, subprocess.TimeoutExpired) as e:
                self.info["status"] = "idle"
                raise RuntimeError(f"The download failed, nothing was changed: {e}")
            self.info["status"] = "restarting"
        for tid, proc in list(engine.procs.items()):
            try:
                os.killpg(proc.pid, 9)
            except OSError:
                pass
        threading.Thread(target=restart, daemon=True).start()


def restart():
    time.sleep(1.0)  # let the answer reach the browser first
    if os.environ.get("INVOCATION_ID"):  # running as the systemd service
        subprocess.Popen(["systemctl", "--user", "restart", "lighthouse"], start_new_session=True)
        return
    os.execv(sys.executable, [sys.executable, *sys.argv])
