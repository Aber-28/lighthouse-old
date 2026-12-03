"""Install Claude Code / Codex and sign them in, from the web page.

Installs go into ~/.local/bin for your user only (no sudo, no Node.js needed):
  Claude Code: Anthropic's own installer (https://claude.ai/install.sh)
  Codex:       the official binary from github.com/openai/codex releases
Sign-in is done in the browser, so it also works from another device:
  Claude Code: `claude auth login --claudeai` prints a link; you sign in and paste the code back
  Codex:       `codex login --device-auth` prints a link and a one-time code to enter there
"""

import json
import os
import platform
import re
import subprocess
import threading
import time

from . import providers

ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07|\r")
URL = re.compile(r"https://[^\s\"'<>]+")
PERCENT = re.compile(r"(\d{1,3}(?:\.\d+)?)\s?%")
DEVICE_CODE = re.compile(r"\b[A-Z0-9]{4,5}-[A-Z0-9]{4,5}\b")


def _codex_install_cmd():
    arch = {"x86_64": "x86_64", "amd64": "x86_64", "aarch64": "aarch64", "arm64": "aarch64"}.get(platform.machine().lower())
    if not arch:
        return None
    name = f"codex-{arch}-unknown-linux-musl"
    url = f"https://github.com/openai/codex/releases/latest/download/{name}.tar.gz"
    return ("set -eo pipefail; t=$(mktemp -d); echo 'Downloading Codex…'; "
            f"curl -fL --progress-bar {url} | tar xz -C \"$t\"; "
            f"mkdir -p \"$HOME/.local/bin\"; mv \"$t/{name}\" \"$HOME/.local/bin/codex\"; chmod +x \"$HOME/.local/bin/codex\"; "
            "rm -rf \"$t\"; echo 'Installed to ~/.local/bin/codex'")


def install_cmd(cli):
    if cli == "claude":
        return ("set -eo pipefail; echo 'Running the Claude Code installer from claude.ai…'; "
                "curl -fsSL https://claude.ai/install.sh | bash; "
                "test -x \"$HOME/.local/bin/claude\" || command -v claude >/dev/null || "
                "{ echo 'Claude Code did not install.'; exit 1; }")
    return _codex_install_cmd()


def login_args(cli):
    exe = providers.find(cli)
    if not exe:
        return None
    if cli == "claude":
        return [exe, "auth", "login", "--claudeai"]
    return [exe, *providers.FORCE_CHATGPT, "login", "--device-auth"]


class Tools:
    """One job at a time per CLI: an install or a sign-in, with its live output.

    What Lighthouse installs or signs in is written to ~/.lighthouse/installed.json, so the uninstaller can
    remove exactly that and leave alone anything you had set up yourself."""

    def __init__(self, home=None):
        self.jobs = {}
        self.lock = threading.Lock()
        self.record_path = os.path.join(home, "installed.json") if home else None

    def record(self, cli, what):
        if not self.record_path:
            return
        try:
            with open(self.record_path) as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        data.setdefault(cli, {})[what] = True
        with open(self.record_path, "w") as f:
            json.dump(data, f, indent=1)

    def view(self, cli):
        j = self.jobs.get(cli)
        if not j:
            return None
        out = {k: j[k] for k in ("kind", "status", "log", "url", "code", "needs_code", "code_sent", "error",
                                 "progress", "step", "started")}
        out["elapsed"] = int(time.time() - j["started"])
        return out

    def _start(self, cli, kind, args, shell=False):
        with self.lock:
            j = self.jobs.get(cli)
            if j and j["status"] == "running":
                return False, "Already busy. Wait for it to finish or cancel it."
            env = providers.clean_env()
            env["PATH"] = os.path.expanduser("~/.local/bin") + os.pathsep + env.get("PATH", "")
            env.setdefault("BROWSER", "true")  # nothing to open on a server; we show the link instead
            try:
                proc = subprocess.Popen(args, shell=shell, executable="/bin/bash" if shell else None,
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                        env=env, start_new_session=True)
            except OSError as e:
                return False, f"Could not start: {e}"
            job = {"kind": kind, "status": "running", "log": "", "url": "", "code": "", "needs_code": False,
                   "code_sent": False, "error": "", "progress": None, "step": "Starting…",
                   "started": time.time(), "proc": proc}
            self.jobs[cli] = job
        threading.Thread(target=self._watch, args=(cli, job), daemon=True).start()
        return True, ""

    def _watch(self, cli, job):
        proc = job["proc"]
        fd = proc.stdout.fileno()
        timer = threading.Timer(900, proc.kill)  # 15 minutes is plenty for either job
        timer.start()
        while True:
            chunk = os.read(fd, 4096)
            if not chunk:
                break
            text = ANSI.sub("", chunk.decode(errors="replace"))
            job["log"] = (job["log"] + text)[-6000:]
            pct = PERCENT.findall(text)
            if pct:
                job["progress"] = min(100.0, float(pct[-1]))
            lines = [l.strip(" #>") for l in text.splitlines() if re.search(r"[A-Za-z]{3}", l) and not PERCENT.search(l)]
            if lines:
                job["step"] = lines[-1][:160]
            if job["kind"] == "login":
                if not job["url"]:
                    urls = [u for u in URL.findall(job["log"]) if "auth" in u or "login" in u or "oauth" in u]
                    if urls:
                        job["url"] = urls[0].rstrip(".,)")
                if cli == "codex" and not job["code"]:
                    m = DEVICE_CODE.search(job["log"])
                    if m:
                        job["code"] = m.group(0)
                if cli == "claude" and "code" in text.lower():
                    job["needs_code"] = True
                    job["code_sent"] = False
        proc.wait()
        timer.cancel()
        providers._signin_cache.pop(cli, None)
        if job["status"] == "cancelled":
            return
        if proc.returncode == 0:
            job["status"] = "done"
            job["progress"] = 100.0
            if job["kind"] == "install" and not job.get("had_it"):
                self.record(cli, "installed")
            elif job["kind"] == "login":
                self.record(cli, "signed_in")
        else:
            job["status"] = "failed"
            job["error"] = explain(job["log"], proc.returncode)

    def install(self, cli):
        cmd = install_cmd(cli)
        if not cmd:
            return False, f"This computer's processor ({platform.machine()}) has no ready-made Codex download."
        had_it = bool(providers.find(cli))
        ok, err = self._start(cli, "install", cmd, shell=True)
        if ok:
            self.jobs[cli]["had_it"] = had_it
        return ok, err

    def login(self, cli):
        args = login_args(cli)
        if not args:
            return False, "Install it first."
        return self._start(cli, "login", args)

    def send_code(self, cli, code):
        j = self.jobs.get(cli)
        if not j or j["status"] != "running" or j["kind"] != "login":
            return False, "No sign-in is waiting for a code."
        try:
            j["proc"].stdin.write((code.strip() + "\n").encode())
            j["proc"].stdin.flush()
        except OSError:
            return False, "The sign-in had already stopped. Start it again."
        j["needs_code"] = False
        j["code_sent"] = True
        return True, ""

    def cancel(self, cli):
        j = self.jobs.get(cli)
        if j and j["status"] == "running":
            j["status"] = "cancelled"
            try:
                os.killpg(j["proc"].pid, 9)
            except OSError:
                pass
        return True, ""


def explain(log, code):
    low = log.lower()
    if "could not resolve" in low or "failed to connect" in low or "network" in low:
        return "Could not reach the download or sign-in server. Is this computer online?"
    if "curl: command not found" in low or "curl: not found" in low:
        return "curl is needed: sudo apt-get install -y curl"
    if "no space left" in low:
        return "The disk is full."
    if "permission denied" in low:
        return "Not allowed to write to ~/.local/bin. Check the permissions of your home folder."
    if "invalid" in low and "code" in low:
        return "That code was not accepted. Start the sign-in again and paste the newest code."
    last = [l for l in log.strip().splitlines() if l.strip()][-1:] or [f"exit code {code}"]
    return "It stopped with: " + last[0][:300]
