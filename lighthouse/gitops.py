"""Git for roles whose work gets reviewed: one branch per task, merged into main once you approve."""

import os
import shutil
import subprocess

IGNORE = "skills/\nnotes/\n"
ID = ["-c", "user.name=Lighthouse", "-c", "user.email=lighthouse@localhost", "-c", "commit.gpgsign=false"]


def available():
    return shutil.which("git") is not None


def git(ws, *args, check=True):
    p = subprocess.run(["git", *ID, *args], cwd=ws, capture_output=True, text=True, timeout=120)
    if check and p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout).strip()[-500:] or f"git {args[0]} failed")
    return p.stdout


def ensure_repo(ws):
    if not os.path.isdir(os.path.join(ws, ".git")):
        git(ws, "init", "-q", "-b", "main")
    path = os.path.join(ws, ".gitignore")
    if not os.path.exists(path):
        with open(path, "w") as f:
            f.write(IGNORE)
    if not git(ws, "rev-parse", "--verify", "-q", "main", check=False).strip():
        git(ws, "add", "-A")
        git(ws, "commit", "-q", "--allow-empty", "-m", "Start")


def save(ws, message):
    """Commit whatever changed on the current branch. Returns True if there was something."""
    git(ws, "add", "-A")
    if not git(ws, "status", "--porcelain").strip():
        return False
    git(ws, "commit", "-q", "-m", message[:200])
    return True


def checkout_task(ws, branch):
    ensure_repo(ws)
    current = git(ws, "rev-parse", "--abbrev-ref", "HEAD").strip()
    if current != branch:
        save(ws, f"Unfinished work on {current}")
        exists = git(ws, "rev-parse", "--verify", "-q", branch, check=False).strip()
        git(ws, "checkout", "-q", *([branch] if exists else ["-b", branch, "main"]))


def diff(ws, branch, limit=40000):
    """What the task changed compared with main."""
    stat = git(ws, "diff", "--stat", f"main...{branch}", check=False).strip()
    text = git(ws, "diff", f"main...{branch}", check=False)
    if len(text) > limit:
        text = text[:limit] + "\n… (cut short)"
    return stat, text


def merge(ws, branch, message):
    git(ws, "checkout", "-q", "main")
    p = subprocess.run(["git", *ID, "merge", "--no-ff", "-q", "-m", message[:200], branch], cwd=ws,
                       capture_output=True, text=True, timeout=120)
    if p.returncode != 0:
        git(ws, "merge", "--abort", check=False)
        raise RuntimeError("The changes clash with other work on main, so they were not merged.")
