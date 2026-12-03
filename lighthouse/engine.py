"""The engine: one worker per role takes queued tasks and runs them on the role's AI.

Around each run it: keeps a handover note so Claude and Codex can take over from each other, retries
hiccups, saves what the agent learned as skills, routes hand-offs and hires, keeps code work on its own
git branch for review, and stops for your approval when needed."""

import json
import os
import re
import threading
import time
import traceback

from .projects import ProjectsMixin, steps_of
from . import gitops, names, providers
from .providers import ProviderError, runner

BLOCK = re.compile(r"```(lighthouse-task|lighthouse-status|lighthouse-hire|lighthouse-secret|lighthouse-plan|lighthouse-helpers|lighthouse-route|lighthouse-fact)\s*\n(.*?)```", re.S)
EXTRA_BLOCK = re.compile(r"```(lighthouse-route|lighthouse-fact)\s*\n(.*?)```", re.S)
PROJECT_BLOCK = re.compile(r"```(lighthouse-plan|lighthouse-helpers)\s*\n(.*?)```", re.S)
OTHER = {"claude": "codex", "codex": "claude"}
NAMES = {"claude": "Claude Code", "codex": "Codex"}

LIMIT_WORDS = ("usage limit", "rate limit", "limit reached", "hit your limit", "429", "quota", "credit balance",
               "out of credits", "too many requests")
AUTH_WORDS = ("not signed in", "401", "unauthorized", "unauthorised", "please log in", "please login",
              "login expired", "token expired", "invalid api key", "authentication")
TRANSIENT_WORDS = ("overloaded", "529", "503", "502", "timed out", "timeout", "econnreset", "connection reset",
                   "network", "temporarily unavailable")


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "role"


def parse_blocks(text):
    """Returns (clean_text, handoffs, status) from an agent's reply. Hires come back via parse_all."""
    clean, handoffs, _, status = parse_all(text)
    return clean, handoffs, status


def parse_all(text):
    clean, handoffs, hires, status, _ = parse_everything(text)
    return clean, handoffs, hires, status


def parse_everything(text):
    handoffs, hires, status, asks = [], [], None, []
    for kind, body in BLOCK.findall(text or ""):
        try:
            data = json.loads(body)
        except ValueError:
            continue
        if not isinstance(data, dict):
            continue
        if kind == "lighthouse-task" and data.get("title"):
            handoffs.append(data)
        elif kind == "lighthouse-secret" and data.get("name"):
            asks.append(data)
        elif kind == "lighthouse-hire" and data.get("title"):
            hires.append(data)
        elif kind == "lighthouse-status":
            status = data
    clean = BLOCK.sub("", text or "").strip()
    return clean, handoffs, hires, status, asks


def extra_blocks(text):
    """The route block (pass this same task to a teammate) and fact blocks (things to remember about your setup)."""
    route, facts = None, []
    for kind, body in EXTRA_BLOCK.findall(text or ""):
        try:
            data = json.loads(body)
        except ValueError:
            continue
        if not isinstance(data, dict):
            continue
        if kind == "lighthouse-route" and data.get("role"):
            route = data
        elif kind == "lighthouse-fact" and str(data.get("fact", "")).strip():
            facts.append(str(data["fact"]).strip()[:300])
    return route, facts


APPROVAL_WORDS = re.compile(r"\b(may i|can i go ahead|shall i|should i|ok to|okay to|approve|go ahead|proceed|"
                            r"allow me|is it ok|is that ok|permission)\b", re.I)


# Three access levels, set per agent with a slider. Older versions used "full" and "safe".
LEVELS = {"strict": "Supervised", "cautious": "Cautious", "autonomous": "Autonomous"}
OLD_LEVELS = {"full": "autonomous", "safe": "cautious"}


def level(role, team="cautious"):
    """An agent's own level, or the team's when it follows the team ("inherit")."""
    a = role["access"]
    if a == "inherit":
        a = team
    return a if a in LEVELS else OLD_LEVELS.get(a, "cautious")


def run_access(lvl):
    """What the AI tool itself allows: Supervised agents can only look until you approve a step."""
    return "readonly" if lvl == "strict" else "full"


SAFETY = {
    "autonomous": "You are AUTONOMOUS: get on with the work without asking. Stop and ask (status needs-you) only "
                  "before something destructive or irreversible: deleting data or backups, wiping or formatting "
                  "disks, dropping databases, removing services or users, or anything that could lose data.",
    "cautious": "You are CAUTIOUS: go ahead with normal work on your own, including running a command or writing "
                "and running a small script that does something small. Stop and ask (status needs-you) before "
                "anything destructive or irreversible (deleting data, wiping disks, dropping databases) and before "
                "any big change: installing or removing software, changing system, network or firewall settings, "
                "restarting or reconfiguring services people rely on, changing many files at once, or anything "
                "that costs money. Say in plain words what you want to do and why.",
    "strict": "You are SUPERVISED: you may only look (read files, check status, search). Every action that is not "
              "read-only needs the person's approval first, even small ones like writing a file or running a "
              "command that changes something. Do all the looking you need, then stop and ask (status needs-you), "
              "listing in plain words exactly what you want to do. When they approve, your next turn can do exactly "
              "that, and nothing more.",
}


# Models. Claude Code takes "opus", "sonnet" or "haiku"; for Codex, "low" / "medium" / "high" is how hard it thinks.
TIERS = {"claude": {"simple": "haiku", "medium": "sonnet", "hard": "opus"},
         "codex": {"simple": "low", "medium": "medium", "hard": "high"}}
HARD_WORDS = ("code", "script", "build", "debug", "fix", "refactor", "migrate", "architecture", "security", "design",
              "deploy", "install", "configure", "automation", "database", "performance", "integrat")
SIMPLE_WORDS = ("summar", "list", "check", "look up", "find out", "what is", "remind", "rename", "status", "translate")


def guess_difficulty(task):
    text = f"{task['title']} {task['details']}".lower()
    if any(w in text for w in HARD_WORDS) or len(text) > 1200:
        return "hard"
    if any(w in text for w in SIMPLE_WORDS) and len(text) < 300:
        return "simple"
    return "medium"


def classify(message):
    low = message.lower()
    if any(w in low for w in LIMIT_WORDS):
        return "limit"
    if any(w in low for w in AUTH_WORDS):
        return "auth"
    if any(w in low for w in TRANSIENT_WORDS):
        return "transient"
    return "other"


class Engine(ProjectsMixin):
    def __init__(self, store, home):
        self.store = store
        self.home = home
        self.busy = {}      # role_id -> task_id
        self.procs = {}     # task_id -> running process
        self.limited = {}   # provider -> time its usage limit is expected to reset
        from .keeper import Keeper
        self.keeper = Keeper(self)
        self._starting = set()   # projects whose approved plan is being set up
        self.lock = threading.Lock()
        self.running = False
        self.paused = ""    # when set (the reason), no new tasks start; running ones finish
        self.stuck = {}     # task_id -> why it was stopped
        self.retry_pause = 10

    # Folders
    def workspace(self, role):
        ws = os.path.join(self.home, "workspaces", f"role-{role['id']}")
        os.makedirs(os.path.join(ws, "skills"), exist_ok=True)
        os.makedirs(os.path.join(ws, "notes"), exist_ok=True)
        return ws

    def skills(self, role):
        d = os.path.join(self.workspace(role), "skills")
        out = []
        for name in sorted(os.listdir(d)):
            p = os.path.join(d, name)
            if name.endswith(".md") and os.path.isfile(p):
                with open(p, errors="replace") as f:
                    first = f.readline().strip().lstrip("# ").strip()
                out.append({"role": role["name"], "role_id": role["id"], "name": name,
                            "about": first[:200], "mtime": os.path.getmtime(p)})
        return out

    def _snapshot(self, role):
        return {s["name"]: s["mtime"] for s in self.skills(role)}

    # Naming
    def name_for(self, title, job, exclude_id=None):
        taken = [r["name"] for r in self.store.roles() if r["id"] != exclude_id]
        return names.suggest(*self.name_choice(), title, job, taken)

    def name_options(self, title, job, exclude_id=None, avoid=()):
        taken = [r["name"] for r in self.store.roles() if r["id"] != exclude_id]
        return names.suggest_many(*self.name_choice(), title, job, taken, avoid=avoid)

    def model_for(self, role, task, provider):
        """The model for this run: the agent's own, its backup when the other AI takes over, or an automatic pick."""
        if task["payload"].get("stronger"):
            return TIERS[provider]["hard"]
        if role["provider"] == "auto":   # Auto AI: the model setting is a tier that works on either AI
            tier = {"best": "hard", "balanced": "medium", "fast": "simple"}.get(role["model"])
            if tier:
                return TIERS[provider][tier]
            model = "auto"
        else:
            model = role["model"] if provider == role["provider"] else role["backup_model"]
        if model != "auto":
            return model
        level = task["payload"].get("difficulty") or self.rate_difficulty(task)
        if not task["payload"].get("difficulty"):
            self.store.update_task(task["id"], payload=dict(task["payload"], difficulty=level))
        picked = TIERS[provider][level]
        self.store.log(task["id"], "model", f"Auto picked {picked} ({level} task)")
        return picked

    def rate_difficulty(self, task):
        """Asks a fast model how hard the task is; falls back to a quick guess."""
        guess = guess_difficulty(task)
        if os.environ.get("LIGHTHOUSE_MOCK") == "1" or not providers.signin("claude")["ok"]:
            return guess
        import tempfile
        prompt = ("How hard is this task for an AI assistant? Reply with exactly one word: simple, medium or hard.\n"
                  "simple = quick lookups, short summaries, small checks. medium = normal multi-step work. "
                  "hard = writing or debugging code, system changes, careful reasoning.\n\n"
                  f"Task: {task['title']}\n{task['details'][:1500]}")
        try:
            with tempfile.TemporaryDirectory() as tmp:
                out = runner("claude")(prompt, tmp, model="haiku", access="readonly")
            word = out["text"].strip().lower().split()[0].strip(".") if out["text"].strip() else ""
            return word if word in ("simple", "medium", "hard") else guess
        except (ProviderError, OSError, IndexError):
            return guess

    def team_access(self):
        return self.store.get("access_default", "cautious")

    def name_choice(self):
        """(themes, custom themes) you picked. Older versions stored a single theme."""
        s = self.store
        themes = s.get("name_themes")
        custom = s.get("name_customs")
        if themes is None:
            themes = [s.get("name_theme", "jobs")]
            old = s.get("name_custom", "")
            custom = [old] if old and "custom" in themes else []
        return names.normalise(themes, custom or [])

    def rename_all(self):
        """Give every role a name from the chosen themes, and a fresh profile to match (runs in the background)."""
        for r in self.store.roles():
            name = self.name_for(r["title"], r["job"], exclude_id=r["id"])
            if name and name != r["name"]:
                self.store.save_role({"name": name}, r["id"])
                self.write_profile(r["id"])
                self.find_picture(r["id"])
        self.fill_profiles()

    def write_profile(self, role_id):
        r = self.store.role(role_id)
        if r:
            text = names.write_profile(r["name"], r["title"], r["job"], bool(r["is_lead"]), names.theme_hint(*self.name_choice()))
            self.store.save_role({"profile": text}, role_id)

    def fill_profiles(self):
        """Write a profile for any agent that doesn't have one yet."""
        for r in self.store.roles():
            if not r["profile"].strip():
                self.write_profile(r["id"])

    # Pictures
    def find_picture(self, role_id):
        """Looks the agent's character up online and keeps its picture (in the background)."""
        from . import avatars

        def go():
            r = self.store.role(role_id)
            if not r or r["avatar"] in ("upload", "link"):
                return
            themes, custom = self.name_choice()
            labels = [t["label"] for t in names.THEMES if t["id"] in themes and t["id"] != "jobs"] + custom
            found = None
            if r["name"].lower() != r["title"].lower() and labels and os.environ.get("LIGHTHOUSE_MOCK") != "1":
                try:
                    found = avatars.look_up(r["name"], labels)
                except Exception as e:   # offline, blocked, or an odd answer: keep the initials
                    print(f"Picture lookup for {r['name']} failed: {e}", flush=True)
            if found:
                avatars.save(self.home, role_id, found[0], found[1])
                self.store.save_role({"avatar": found[2][:120], "avatar_v": time.time()}, role_id)
            else:
                avatars.clear(self.home, role_id)
                self.store.save_role({"avatar": "", "avatar_v": time.time()}, role_id)
        threading.Thread(target=go, daemon=True).start()

    def profile_later(self, role_id):
        threading.Thread(target=self.write_profile, args=(role_id,), daemon=True).start()

    # Skills you add or edit by hand
    def skill_path(self, role, name):
        base = slug(os.path.splitext(os.path.basename(str(name)))[0])[:60] or "skill"
        return os.path.join(self.workspace(role), "skills", base + ".md")

    def save_skill(self, role, name, content, old=None):
        path = self.skill_path(role, name)
        if old:
            old_path = self.skill_path(role, old)
            if old_path != path and os.path.exists(old_path):
                os.remove(old_path)
        with open(path, "w") as f:
            f.write(content.strip() + "\n")
        return os.path.basename(path)

    def delete_skill(self, role, name):
        path = self.skill_path(role, name)
        if os.path.exists(path):
            os.remove(path)

    # Loop
    def start(self):
        self.store.reset_running()
        self.protect_baseline()
        for r in self.store.roles():   # agents from before pictures existed get one now
            if not r["avatar_v"]:
                self.find_picture(r["id"])
        self.running = True
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while self.running:
            try:
                self.tick()
                self.meeting_due()
            except Exception:
                traceback.print_exc()
            time.sleep(1)

    def reset_time(self, provider):
        """When an AI that hit its limit should be usable again: the real reset time if it reported one."""
        u = providers.USAGE.get(provider) or {}
        now = time.time()
        times = [w["resets"] for w in (u.get("session"), u.get("week"))
                 if w and w.get("resets") and w["resets"] > now and w.get("pct", 0) >= 90]
        return min(times) if times else now + 3 * 3600

    # Daily meeting: the Lead tells the whole team, at a high level, what everyone did and what it means.
    def meeting_due(self):
        if not self.store.get("meeting_on", True) or self.paused or getattr(self, "_meeting_busy", False):
            return
        at = self.store.get("meeting_time", "08:30")
        now = time.localtime()
        today = time.strftime("%Y-%m-%d", now)
        if time.strftime("%H:%M", now) < at or self.store.get("meeting_last_day") == today:
            return
        self.store.set("meeting_last_day", today)
        self.hold_meeting_later()

    def hold_meeting_later(self, force=False):
        if getattr(self, "_meeting_busy", False):
            return
        self._meeting_busy = True

        def go():
            try:
                self.hold_meeting(force)
            except Exception as e:
                traceback.print_exc()
                self.store.set("meeting_error", f"The meeting couldn't be held: {e}")
            finally:
                self._meeting_busy = False
        threading.Thread(target=go, daemon=True).start()

    def hold_meeting(self, force=False):
        lead = self.store.lead()
        if not lead:
            return None
        briefings = self.store.get("briefings", [])
        since = briefings[-1]["at"] if briefings else time.time() - 86400
        names = {r["id"]: f"{r['name']} ({r['title']})" for r in self.store.roles()}
        recent = [t for t in self.store.tasks(400) if t["updated"] >= since and t["kind"] != "hire"]
        waiting = [t for t in self.store.tasks(400) if t["status"] in ("queued", "needs_you", "active")]
        if not recent and not force:
            return None   # a quiet day: no meeting, no quota used
        lines = []
        for t in sorted(recent, key=lambda t: t["updated"]):
            full = self.store.task(t["id"])
            summary = (full["output"] or full["question"] or "").replace("\n", " ")[:300]
            lines.append(f"- {names.get(t['role_id'], 'Someone')}: #{t['id']} {t['title']} [{t['status']}] {summary}")
        todo = [f"- {names.get(t['role_id'], 'Someone')}: #{t['id']} {t['title']} [{t['status']}]" for t in waiting][:30]
        prompt = f"""You are {lead['name']}, the Lead of a small AI team run by Lighthouse. Hold the daily team meeting.
Write one short daily team briefing for the person and for every teammate. Everyone reads it before their
next task, so they know what the others did.

Work since the last meeting:
{chr(10).join(lines[:60]) or '- (nothing finished)'}

Still open:
{chr(10).join(todo) or '- (nothing open)'}

Use exactly these headings:
## What the team did
One line per teammate who worked: who did what, at a high level.
## What it means for everyone
How that work affects the others or the person's systems ("Ops changed the firewall, so the Developer should
test remote access"). Skip anything that affects nobody.
## Stuck or needs you
## Today's plan
Plain, simple English. No code, commands or file paths. Under 220 words. Reply with only the briefing."""
        if os.environ.get("LIGHTHOUSE_MOCK") == "1":
            text = ("## What the team did\n" + "\n".join(f"- {l[2:80]}" for l in lines[:5]) +
                    "\n## What it means for everyone\n- Nothing affects anyone else.\n## Stuck or needs you\n- Nothing."
                    "\n## Today's plan\n- Carry on with the open tasks.")
        else:
            import tempfile
            provider, _ = self.pick_provider(lead)
            with tempfile.TemporaryDirectory() as tmp:
                out = runner(provider)(prompt, tmp, model=TIERS[provider]["medium"], access="readonly")
            text = out["text"].strip()
            text = text[text.index("##"):] if "##" in text else text
        entry = {"at": time.time(), "by": lead["name"], "text": text[:4000]}
        self.store.set("briefings", (briefings + [entry])[-14:])
        self.store.set("meeting_error", "")
        return entry

    def latest_briefing(self):
        b = self.store.get("briefings", [])
        return b[-1] if b else None

    def tick(self):
        """Start the next queued task for every role that is free, and close projects whose work is all done."""
        self.project_tick()
        self.waiting_tick()
        if self.paused:
            return
        providers.TIMEOUT = max(5, int(self.store.get("task_minutes", 30))) * 60
        for role in self.store.roles():
            with self.lock:
                if role["id"] in self.busy:
                    continue
                task = self.store.next_queued(role["id"])
                if not task:
                    continue
                self.busy[role["id"]] = task["id"]
                self.store.update_task(task["id"], status="running")
            threading.Thread(target=self._run_safe, args=(role, task), daemon=True).start()

    def _run_safe(self, role, task):
        try:
            self.run_task(role, task)
        except ProviderError as e:
            self.handle_failure(task, self.stuck.pop(task["id"], "") or str(e))
        except Exception as e:
            traceback.print_exc()
            self._fail(task["id"], f"Something went wrong inside Lighthouse: {e}")
        finally:
            self.keeper.revoke(task["id"])
            self.stuck.pop(task["id"], None)
            self.guard_self(task)
            with self.lock:
                self.busy.pop(role["id"], None)

    def handle_failure(self, task, msg):
        """Guardrail: try again a few times, then ask you: try again, use a stronger model, or stop."""
        now = self.store.task(task["id"])
        if not now or self.stopped(task["id"]):   # cancelled, or you took over
            return
        low = msg.lower()
        if "not installed" in low or "sign in" in low or "usage limit" in low:
            return self._fail(task["id"], msg)     # trying again won't help
        attempts = int(now["payload"].get("attempts", 0)) + 1
        limit = max(1, int(self.store.get("max_attempts", 3)))
        payload = dict(now["payload"], attempts=attempts, last_error=msg[:500])
        if attempts < limit:
            self.store.update_task(task["id"], status="queued", payload=payload, session="", answer="")
            self.store.log(task["id"], "retry", f"Attempt {attempts} of {limit} didn't work ({msg[:200]}). Trying again.")
            return
        q = (f"This task didn't work after {attempts} {'try' if attempts == 1 else 'tries'}. The last problem: {msg[:300]} "
             "Try again, try again with a more capable model, or stop?")
        payload["retry_ask"] = True
        self.store.update_task(task["id"], status="needs_you", question=q, payload=payload, output=msg)
        self.store.log(task["id"], "ask", q)

    def watch(self, tid):
        """Logs an agent's activity, and stops it if it keeps repeating the same step (stuck in a loop)."""
        recent = []

        def on_event(kind, text):
            self.store.log(tid, kind, text)
            if kind != "tool":
                return
            recent.append(text)
            del recent[:-12]
            if recent.count(text) >= self.LOOP_LIMIT and tid not in self.stuck:
                self.stuck[tid] = f"The agent got stuck repeating the same step ({text[:120]}), so it was stopped."
                self.store.log(tid, "stuck", self.stuck[tid])
                proc = self.procs.get(tid)
                if proc:
                    try:
                        os.killpg(proc.pid, 9)
                    except OSError:
                        proc.kill()
        return on_event

    LOOP_LIMIT = 6

    # Guardrail: agents leave Lighthouse itself alone unless you approved the change
    def protect_baseline(self):
        from .updater import REPO_DIR
        self.repo_dir = REPO_DIR
        self.protect = False
        if os.path.isdir(os.path.join(REPO_DIR, ".git")) and gitops.available():
            status = gitops.git(REPO_DIR, "status", "--porcelain", check=False)
            self.protect = not status.strip()   # a copy with local edits (development) is left as it is

    def guard_self(self, task):
        if not getattr(self, "protect", False):
            return
        status = gitops.git(self.repo_dir, "status", "--porcelain", check=False).strip()
        if not status:
            return
        current = self.store.task(task["id"]) or task
        if current["payload"].get("self_ok"):
            self.store.log(task["id"], "self", "Changes to Lighthouse's own files were kept (you approved them)")
            return
        gitops.git(self.repo_dir, "checkout", "--", ".", check=False)
        gitops.git(self.repo_dir, "clean", "-fdq", check=False)
        self.store.log(task["id"], "self", "An agent changed Lighthouse's own files without your approval, so the changes were undone")

    def _fail(self, tid, msg):
        self.store.log(tid, "error", msg)
        self.store.update_task(tid, status="failed", output=msg)

    # Which AI runs this turn
    def limited_now(self, provider):
        until = self.limited.get(provider, 0)
        if until and until < time.time():
            self.limited.pop(provider, None)
            return False
        return bool(until)

    def usable(self, p):
        return not self.limited_now(p) and not self.quota_full(p) and providers.signin(p)["ok"]

    def quota_full(self, p):
        """Guardrail: stop starting work on an AI whose session or weekly limit is (almost) used up."""
        u = providers.USAGE.get(p) or {}
        now = time.time()
        for w in (u.get("session"), u.get("week")):
            if w and w.get("pct", 0) >= 98 and (not w.get("resets") or w["resets"] > now):
                return True
        return False

    def auto_provider(self):
        """Auto AI: whichever is ready and has the most quota left (Claude Code when it's a tie)."""
        ready = [p for p in ("claude", "codex") if self.usable(p)]
        if not ready:
            return "claude"
        left = lambda p: -max(((providers.USAGE.get(p) or {}).get(k) or {}).get("pct", 0) for k in ("session", "week"))  # noqa: E731
        return max(ready, key=left)

    def pick_provider(self, role):
        if role["provider"] == "auto":
            return self.auto_provider(), ""
        want = role["provider"]
        other = OTHER[want]
        usable = self.usable
        if usable(want):
            return want, ""
        if usable(other):
            why = ("has hit its usage limit" if self.limited_now(want) or self.quota_full(want)
                   else "is not signed in")
            return other, f"{NAMES[want]} {why}, so {NAMES[other]} is doing this step"
        return want, ""

    # One task
    def run_task(self, role, task):
        tid = task["id"]
        if task["kind"] == "review":
            return self.run_review(role, task)
        budget = role["budget"] or 0
        if budget > 0 and not task["allow_over"]:
            spent = self.store.spent_this_month(role["id"])
            if spent >= budget:
                q = f"Budget reached: {role['name']} has used ${spent:.2f} of its ${budget:.2f} monthly budget. Run this task anyway?"
                self.store.log(tid, "budget", q)
                self.store.update_task(tid, status="needs_you", question=q, answer="")
                return

        ws = self.workspace(role)
        branch = ""
        if role["review"] and gitops.available():
            branch = task["branch"] or f"task-{tid}"
            gitops.checkout_task(ws, branch)
            if branch != task["branch"]:
                self.store.update_task(tid, branch=branch)
        before = self._snapshot(role)

        # Safe roles can't run commands that change things. When you approve a request,
        # that one follow-up turn runs with full access so the agent can do what you approved.
        lvl = level(role, self.team_access())
        access = run_access(lvl)
        if access != "full" and task["answer"].startswith("Approved"):
            access = "full"
            self.store.log(tid, "access", "You approved, so this turn runs with full access")
        if self.planning(task):
            access = "readonly"   # planning only looks; nothing changes until you approve the plan

        provider, why = self.pick_provider(role)
        switched_note = why
        tried = set()
        result = None
        for attempt in range(4):
            tried.add(provider)
            same_ai = provider == (task["provider_used"] or provider)
            resuming = bool(task["answer"] and task["session"] and same_ai and not switched_note)
            prompt = self.resume_prompt(task) if resuming else self.prompt(role, task, branch, switched_note)
            self.store.log(tid, "start", f"{role['name']} is working on it with {NAMES[provider]}"
                           + (" (look-only)" if access == "readonly" else "")
                           + (" (continuing)" if resuming else "") + (f". {switched_note}." if switched_note else ""))
            try:
                result = runner(provider)(
                    prompt, ws, model=self.model_for(role, task, provider), access=access,
                    session=task["session"] if resuming else "",
                    on_event=self.watch(tid), procs=self.procs, key=tid, env=self.keeper.env_for_run(role, task))
                break
            except ProviderError as e:
                if self.stopped(tid):   # cancelled, or you took over
                    return
                kind = classify(str(e))
                other = OTHER[provider]
                if kind == "limit":
                    self.limited[provider] = self.reset_time(provider)
                if kind in ("limit", "auth") and other not in tried and providers.signin(other)["ok"] \
                        and not self.limited_now(other):
                    switched_note = (f"{NAMES[provider]} stopped ({'usage limit reached' if kind == 'limit' else 'sign-in problem'}), "
                                     f"so {NAMES[other]} is taking over from the handover note")
                    self.store.log(tid, "switch", switched_note)
                    provider = other
                    continue
                if kind == "transient" and attempt < 2:
                    self.store.log(tid, "retry", f"A short hiccup ({str(e)[:120]}). Trying again.")
                    time.sleep(self.retry_pause * (attempt + 1))
                    continue
                raise ProviderError(self.plain_error(kind, provider, str(e)))
        if result is None:
            raise ProviderError("The AI could not finish this task. Try again later.")
        if tid in self.stuck:
            raise ProviderError(self.stuck[tid])

        if self.stopped(tid):   # cancelled, or you took over, while it ran
            return
        if branch:
            gitops.save(ws, f"Task #{tid}: {task['title']}")
        text, handoffs, hires, status, asks = parse_everything(result["text"])
        text = self.scrub_after(role, task, text)
        planning = self.planning(task)
        if planning and handoffs:
            self.store.log(tid, "plan", "Hand-offs ignored: nothing starts until you approve the plan")
            handoffs = []
        from .vault import scrub
        route, facts = extra_blocks(scrub(result["text"], self.vault.values() if self.vault else []))
        self.remember_facts(role, tid, facts)
        state0 = (status or {}).get("state", "done")
        if route and task["kind"] == "work" and not planning and state0 not in ("needs-you", "needs_you", "blocked") \
                and not asks and self.route(role, task, route, text):
            return
        made = []
        for h in handoffs:
            target = self.store.role_by_name(str(h.get("role", ""))) or role
            hold = self.runaway(tid)
            new_id = self.store.add_task(str(h["title"])[:200], str(h.get("details", "")), target["id"], parent_id=tid,
                                         status="needs_you" if hold else "queued", question=hold)
            self.store.log(tid, "handoff", f"Handed task #{new_id} to {target['name']}: {h['title']}")
            made.append(new_id)
            if hold:
                self.store.log(new_id, "ask", hold)
        for h in ([] if task["kind"] == "project" and planning else hires):
            self.propose_hire(role, tid, h)
        for name, mtime in self._snapshot(role).items():
            if name not in before:
                self.store.log(tid, "skill", f"{role['name']} learned skills/{name}")
            elif mtime != before[name]:
                self.store.log(tid, "skill", f"{role['name']} improved skills/{name}")

        state = (status or {}).get("state", "done")
        fields = dict(output=text, session=result["session"] or "", provider_used=provider,
                      cost=task["cost"] + result["cost"], tokens=task["tokens"] + result["tokens"], answer="")
        if self.chat_reply(tid, task, text, fields):
            return
        keeper_q = self.keeper_requests(role, self.store.task(tid), asks)
        planned = (task["kind"] == "project" and planning and not keeper_q
                   and state not in ("needs-you", "needs_you", "blocked"))
        if planned:
            from .vault import scrub
            raw = scrub(result["text"], self.vault.values() if self.vault else [])
            self.after_lead_turn(self.store.task(tid), text, hires, dict(fields, raw=raw))
        elif keeper_q:
            self.store.update_task(tid, status="needs_you", question=keeper_q[0], payload=keeper_q[1], **fields)
            self.store.log(tid, "ask", keeper_q[0])
        elif state in ("needs-you", "needs_you", "blocked"):
            q = (status.get("question") or status.get("reason") or "The agent needs your input.").strip()
            kind = status.get("kind") if status.get("kind") in ("question", "approval") else \
                ("approval" if APPROVAL_WORDS.search(q) else "question")
            payload = dict(self.store.task(tid)["payload"], ask_kind=kind)
            self.store.update_task(tid, status="needs_you", question=q, payload=payload, **fields)
            self.store.log(tid, "ask", q)
        elif branch and gitops.diff(ws, branch)[1].strip():
            self.store.update_task(tid, question="", **fields)
            self.send_to_review(role, self.store.task(tid))
        elif task["kind"] == "project" and (handoffs or hires or self.store.descendants(tid)):
            self.store.update_task(tid, status="active", question="", **fields)
            self.store.log(tid, "plan", "Plan made and work handed out")
        elif made and task["kind"] == "work":
            # Don't call it done yet: when the teammates finish, this task gets their results and gives you the answer.
            payload = dict(self.store.task(tid)["payload"], waiting_for=made)
            self.store.update_task(tid, status="waiting", question="", payload=payload, **fields)
            self.store.log(tid, "handoff", "Waiting for teammates; the answer comes back here")
        else:
            self.store.update_task(tid, status="done", question="", **fields)
            self.store.log(tid, "done", "Finished")

    # One task, one place: passing a whole task on keeps it the same task
    MAX_ROUTES = 3

    def route(self, role, task, r, text):
        target = self.store.role_by_name(str(r.get("role", ""))) or self.role_by_title(str(r.get("role", "")))
        routes = int(task["payload"].get("routes", 0))
        if not target or target["id"] == role["id"] or routes >= self.MAX_ROUTES:
            self.store.log(task["id"], "handoff", f"Couldn't pass it to \"{r.get('role')}\"" +
                           (" (passed on too many times already)" if routes >= self.MAX_ROUTES else ""))
            return False
        brief = str(r.get("details", "")).strip()[:6000]
        details = task["details"] + (f"\n\n**From {role['name']} ({role['title']}):** {brief}" if brief else "")
        payload = {k: v for k, v in task["payload"].items() if k not in ("attempts", "last_error", "retry_ask")}
        payload.update(routes=routes + 1, routed_from=(payload.get("routed_from") or []) + [role["id"]])
        self.store.update_task(task["id"], role_id=target["id"], details=details.strip(), status="queued", question="",
                               answer="", session="", provider_used="", output="", branch="", payload=payload)
        self.store.log(task["id"], "handoff", f"{role['name']} passed this task to {target['name']}" +
                       (f": {text[:200]}" if text else ""))
        return True

    def waiting_tick(self):
        """Tasks waiting for the work they handed out: when it's all finished, they continue with the results."""
        for row in self.store.tasks_with_status("waiting"):
            t = self.store.task(row["id"])
            ids = t["payload"].get("waiting_for")
            if not ids:
                continue
            kids = [self.store.task(i) for i in ids]
            if any(k and k["status"] not in ("done", "failed", "cancelled") for k in kids):
                continue
            parts = []
            for k in kids:
                if not k:
                    continue
                who = self.store.role(k["role_id"])
                parts.append(f"## {k['title']} ({who['name'] if who else 'nobody'}, "
                             f"{'finished' if k['status'] == 'done' else 'stopped'})\n{(k['output'] or '(no report)')[:3000]}")
            payload = {key: v for key, v in t["payload"].items() if key != "waiting_for"}
            self.store.update_task(t["id"], status="queued", payload=payload,
                                   answer="Teammates:\n\n" + "\n\n".join(parts))
            self.store.log(t["id"], "start", "The teammates finished; putting their results together")

    # What the team knows about your setup (shared by every agent)
    def setup_notes(self):
        return str(self.store.get("setup_notes", "") or "")

    def remember_facts(self, role, tid, facts):
        if not facts:
            return
        notes = self.setup_notes()
        have = {l.strip("- ").split(" (from ")[0].lower() for l in notes.splitlines()}
        new = [f for f in facts if f.lower() not in have]
        if not new:
            return
        notes = (notes.rstrip() + "\n" if notes.strip() else "") + "\n".join(f"- {f}" for f in new)
        self.store.set("setup_notes", notes[-8000:])
        self.store.log(tid, "skill", f"{role['name']} noted for the team: " + "; ".join(new)[:300])

    def project_root(self, task):
        cur, n = task, 0
        while cur and n < 50:
            if cur["kind"] == "project":
                return cur
            cur = self.store.task(cur["parent_id"]) if cur["parent_id"] else None
            n += 1
        return None

    def planning(self, task):
        """True for a look-only planning turn: the Lead planning a project, or a teammate writing a plan part."""
        return task["kind"] == "planpart" or (task["kind"] == "project"
                                              and task["payload"].get("stage") in ("scoping", "merging"))

    def stopped(self, tid):
        t = self.store.task(tid)
        return not t or t["status"] in ("failed", "held", "paused", "cancelled")

    def stop_process(self, tid):
        proc = self.procs.get(tid)
        if proc:
            try:
                os.killpg(proc.pid, 9)
            except OSError:
                proc.kill()

    # Chatting with an agent about a task
    def chat(self, tid, text):
        t = self.store.task(tid)
        text = (text or "").strip()[:4000]
        if not t or not text or t["kind"] not in ("work", "project"):
            return False
        p = dict(t["payload"])
        p["chat"] = (p.get("chat") or [])[-40:] + [{"who": "you", "text": text, "at": time.time()}]
        if t["status"] == "running":
            p["chat_waiting"] = True   # it reads it as soon as this turn ends
            self.store.update_task(tid, payload=p)
            self.store.log(tid, "you", "Sent a message (they'll read it when this turn ends)")
            return True
        if t["status"] in ("held", "paused", "waiting"):
            self.store.update_task(tid, payload=p)
            self.store.log(tid, "you", "Sent a message (they'll read it when they start again)")
            return True
        p.pop("retry_ask", None)
        self.store.update_task(tid, status="queued", question="", answer="Chat: " + text, payload=p)
        self.store.log(tid, "you", f"Message: {text[:300]}")
        return True

    def chat_reply(self, tid, task, text, fields):
        """Saves the agent's reply in the chat. If you wrote again while it worked, it answers that next."""
        now = self.store.task(tid)
        p = dict(now["payload"])
        if not (task["answer"].startswith("Chat:") or p.get("chat_waiting")):
            return False
        role = self.store.role(task["role_id"])
        p["chat"] = (p.get("chat") or []) + [{"who": role["name"] if role else "Agent", "text": text, "at": time.time()}]
        if p.pop("chat_waiting", None):
            reply = p["chat"].pop()
            unread = [m for m in p["chat"] if m["who"] == "you" and m["at"] > task["updated"]]
            p["chat"].insert(len(p["chat"]) - len(unread), reply)   # its reply goes before what you sent meanwhile
            self.store.update_task(tid, status="queued", question="", payload=p,
                                   **dict(fields, answer="Chat: " + "\n\n".join(m["text"] for m in unread)))
            self.store.log(tid, "chat", "Reading the message you sent while it worked")
            return True
        self.store.update_task(tid, payload=p)
        return False

    def change_task(self, tid, title, details):
        """Change what a task asks for and start it again from the top."""
        t = self.store.task(tid)
        if not t or t["kind"] not in ("work",) or not (title or "").strip():
            return False
        self.stop_process(tid)
        p = {k: v for k, v in t["payload"].items() if k not in ("retry_ask", "last_error", "attempts", "chat_waiting")}
        self.store.update_task(tid, title=title.strip()[:200], details=(details or "").strip(), status="queued",
                               question="", answer="", session="", output="", payload=p)
        self.store.log(tid, "you", "Changed the task and started it again")
        return True

    # The Dungeon Keeper: secrets for agents, without them ever seeing the values
    vault = None

    def secrets_for(self, role, task):
        """Which secrets this run may use: ones always allowed for this agent, plus ones you allowed for this task."""
        v = self.vault
        if not v or v.locked:
            return []
        supervised = level(role, self.team_access()) == "strict"
        once = set(task["payload"].get("secrets_once", []))
        return [s["id"] for s in v.listing()
                if s["id"] in once or (not supervised and v.access(s["id"], role["id"]) == "always")]

    def keeper_prompt(self, role, task):
        v = self.vault
        if not v:
            return ""
        if v.locked:
            return ("\n# Secrets\nThe Dungeon Keeper's vault is locked right now. If you need a password or key, "
                    "say so (status needs-you) and the person will unlock it.\n")
        now = set(self.secrets_for(role, task))
        listing = v.listing()
        mine = [s for s in listing if s["id"] in now]
        on_request = [s for s in listing if s["id"] not in now and v.access(s["id"], role["id"])]
        if not mine and not on_request and not listing:
            return ""

        def line(s):
            bits = [s["type"].replace("_", " ")] + (["has a username"] if s["username"] else []) \
                + (["two-factor"] if s["has_totp"] or s["type"] == "totp" else []) \
                + ([f"only for {', '.join(s['hosts'])}"] if s["hosts"] else [])
            return f"- {s['name']} ({', '.join(bits)})" + (f": {s['note']}" if s["note"] else "")
        return ("\n# Secrets (kept by the Dungeon Keeper)\n"
                "Passwords, tokens, keys and two-factor codes are kept by the Dungeon Keeper. You never see the values. "
                "To use one, ask the Keeper to run the command for you; it fills the value in and blanks it out of "
                "the output:\n"
                "  lh-keeper run \"NAS admin\" -- ssh {USER}@nas.local uptime\n"
                "  lh-keeper run \"NAS admin\" -- ssh -i {KEYFILE} {USER}@{HOST} df -h\n"
                "  lh-keeper run \"Docker Hub\" --stdin -- docker login -u me --password-stdin\n"
                "  lh-keeper run \"Postgres\" --env PGPASSWORD -- psql -h db.local -U app -c \"select 1\"\n"
                "Placeholders: {SECRET}, {USER}, {TOTP} (current two-factor code), {KEYFILE} (a temporary key file), "
                "{HOST}. Prefer --stdin or --env over {SECRET} on the command line. A secret with hosts only works "
                "in commands aimed at those hosts. `lh-keeper code NAME` gives a current two-factor code; "
                "`lh-keeper list` shows what you can use. Never try to print, save or pass on a secret's value, "
                "and never put one in a file, note, skill or a message to a teammate.\n"
                + ("Ready for you now:\n" + "\n".join(line(s) for s in mine) + "\n" if mine else "")
                + ("You may ask for:\n" + "\n".join(line(s) for s in on_request) + "\n" if on_request else "")
                + "To ask for a secret (one listed above, or one you think the person has), add a block and "
                "finish; the person decides, then you continue:\n```lighthouse-secret\n"
                '{"name": "NAS admin", "why": "one plain sentence"}\n```\n')

    def keeper_requests(self, role, task, asks):
        """Turns an agent's request for a secret into a question for you: allow once, always, or deny."""
        v = self.vault
        for a in asks:
            name, why = str(a.get("name", ""))[:60], str(a.get("why", "")).strip()[:300]
            sid, secret = v.find(name) if v else (None, None)
            if v is None or v.locked:
                q = (f"The Dungeon Keeper: {role['name']} needs the secret \"{name}\", but the vault is locked. "
                     "Unlock it in Settings › Vault, then approve.")
            elif not secret:
                q = (f"The Dungeon Keeper: {role['name']} asked for \"{name}\", which isn't in the vault"
                     + (f" ({why})" if why else "") + ". Add it in Settings › Vault, then approve.")
            elif sid in self.secrets_for(role, task):
                continue   # already allowed
            else:
                q = f"The Dungeon Keeper: {role['name']} wants to use \"{secret['name']}\"" + (f" to {why}" if why else "") + "."
            self.store.vault_log(name, role["name"], task["id"], "asked")
            return q, dict(task["payload"], keeper={"name": name, "sid": sid or ""})
        return None

    def scrub_after(self, role, task, text):
        """Blanks out any secret value an agent wrote: in its reply, its log, its notes and skills."""
        from .vault import scrub
        pairs = self.vault.values() if self.vault else []
        if not pairs:
            return text
        ws = self.workspace(role)
        for sub in ("notes", "skills"):
            d = os.path.join(ws, sub)
            for name in os.listdir(d):
                path = os.path.join(d, name)
                if os.path.isfile(path):
                    with open(path, errors="replace") as f:
                        old = f.read()
                    new = scrub(old, pairs)
                    if new != old:
                        with open(path, "w") as f:
                            f.write(new)
                        self.store.log(task["id"], "keeper", f"Blanked out a secret written in {sub}/{name}")
        self.store.scrub_log(task["id"], pairs)
        return scrub(text, pairs)

    # Guardrail: stop agents handing work to each other without end
    MAX_PROJECT_TASKS = 30
    MAX_CHAIN = 8

    def runaway(self, tid):
        """A question for you when a new hand-off would make a project or a chain of hand-offs too big, else ''."""
        chain, cur, root = 0, self.store.task(tid), None
        while cur and chain < 50:
            if cur["kind"] == "project":
                root = cur
            cur = self.store.task(cur["parent_id"]) if cur["parent_id"] else None
            chain += 1
        if chain >= self.MAX_CHAIN:
            return (f"This would be hand-off number {chain} in a row. Agents may be going round in circles. "
                    "Start this task anyway?")
        kids = self.store.descendants(root["id"]) if root else []
        planned = (sum(1 for _ in steps_of(root["payload"].get("plan") or {})) + sum(k["kind"] == "planpart" for k in kids)
                   if root else 0)
        if root and len(kids) - planned >= self.MAX_PROJECT_TASKS:
            return (f"The project \"{root['title']}\" already has {self.MAX_PROJECT_TASKS} or more tasks. "
                    "Start this one too?")
        return ""

    def plain_error(self, kind, provider, msg):
        if kind == "limit":
            return f"{NAMES[provider]} has reached its usage limit, and no other AI could take over. Try again later."
        if kind == "auth":
            return f"{NAMES[provider]} needs you to sign in again. Click it at the top of Lighthouse."
        if kind == "transient":
            return f"{NAMES[provider]} kept having connection problems. Try again in a few minutes."
        return msg

    # Hiring
    def propose_hire(self, lead, tid, h):
        title = str(h["title"]).strip()[:40]
        payload = {"title": title, "job": str(h.get("job", ""))[:300],
                   "provider": h.get("provider") if h.get("provider") in OTHER else "auto",
                   "name": names.clean(h.get("name", "")), "from_role": lead["id"]}
        why = str(h.get("why", "")).strip()
        q = f"{lead['name']} wants to hire a {title}" + (f": {why}" if why else ".")
        hid = self.store.add_task(f"Hire a {title}", payload["job"], lead["id"], parent_id=tid, kind="hire",
                                  payload=payload, status="needs_you", question=q)
        self.store.log(hid, "ask", q)
        self.store.log(tid, "hire", f"Asked you to approve hiring a {title}")

    def hire_now(self, p, lead=None):
        """Adds a teammate (you approved it). Returns the new role's id."""
        theme = names.theme_hint(*self.name_choice())
        taken = [r["name"] for r in self.store.roles()]
        name = names.clean(p.get("name", "")) if theme and p.get("name") and p["name"].lower() not in {t.lower() for t in taken} \
            else self.name_for(p["title"], p["job"])
        rid = self.store.save_role({"name": name, "title": p["title"], "job": p["job"],
                                    "provider": p.get("provider") if p.get("provider") in OTHER else "auto",
                                    "model": "auto", "backup_model": "auto", "access": "inherit",
                                    "review": 1 if re.search(r"develop|engineer|code|program|script", p["title"] + p["job"], re.I) else 0})
        self.write_profile(rid)
        self.find_picture(rid)
        return rid

    def hire(self, task):
        p = task["payload"]
        rid = self.hire_now(p)
        name = self.store.role(rid)["name"]
        self.store.update_task(task["id"], status="done", question="", output=f"Hired {name} as {p['title']}.")
        self.store.log(task["id"], "done", f"Hired {name} as {p['title']}")
        lead = self.store.role(p.get("from_role")) or self.store.lead()
        if lead:
            nid = self.store.add_task(f"{name} ({p['title']}) has joined", f"You hired {name} as {p['title']}. "
                                      "Carry on with the plan and hand them their part.", lead["id"],
                                      parent_id=task["parent_id"])
            self.store.log(nid, "you", "Hire approved")
        return rid

    # Review
    def reviewer_for(self, role):
        roles = [r for r in self.store.roles() if r["id"] != role["id"]]
        for test in (lambda r: "review" in r["title"].lower(),
                     lambda r: not r["is_lead"] and r["provider"] != role["provider"],
                     lambda r: not r["is_lead"], lambda r: True):
            found = [r for r in roles if test(r)]
            if found:
                return found[0]
        return None

    def send_to_review(self, role, task):
        reviewer = self.reviewer_for(role)
        if not reviewer:
            return self.ask_merge(task, "There is no teammate to review it.")
        rid = self.store.add_task(f"Review: {task['title']}", "", reviewer["id"], parent_id=task["id"], kind="review",
                                  payload={"of": task["id"], "role": role["id"]})
        self.store.update_task(task["id"], status="review")
        self.store.log(task["id"], "review", f"Sent to {reviewer['name']} for review (task #{rid})")

    def run_review(self, reviewer, rtask):
        of = self.store.task(rtask["payload"]["of"])
        worker = self.store.role(rtask["payload"]["role"])
        if not of or not worker:
            return self.store.update_task(rtask["id"], status="done", output="Nothing to review any more.")
        stat, diff = gitops.diff(self.workspace(worker), of["branch"])
        prompt = f"""You are {reviewer['name']}, reviewing a teammate's work for Lighthouse.

{worker['name']} ({worker['title']}) did task #{of['id']}: {of['title']}
{of['details']}

Their summary:
{of['output']}

What changed:
{stat}

```diff
{diff}
```

Check that it does what the task asked, works, and is safe. Do not change any files.
Reply with a short verdict for the person in plain, simple English (no code), then one block:
```lighthouse-status
{{"state": "done", "verdict": "pass"}}
```
or, if it needs fixing, {{"state": "done", "verdict": "changes", "notes": "exactly what to fix, for {worker['name']}"}}"""
        provider, _ = self.pick_provider(reviewer)
        self.store.log(rtask["id"], "start", f"{reviewer['name']} is reviewing it with {NAMES[provider]}")
        model = self.model_for(reviewer, rtask, provider)
        if model in ("haiku", "low", ""):
            model = {"claude": "sonnet", "codex": "medium"}[provider]   # reviews need care
        result = runner(provider)(prompt, self.workspace(reviewer), model=model, access="readonly",
                                  on_event=lambda k, t: self.store.log(rtask["id"], k, t), procs=self.procs,
                                  key=rtask["id"])
        text, _, _, status = parse_all(result["text"])
        verdict = str((status or {}).get("verdict", "pass")).lower()
        notes = str((status or {}).get("notes", "")).strip()
        self.store.update_task(rtask["id"], status="done", output=text, cost=rtask["cost"] + result["cost"],
                               tokens=rtask["tokens"] + result["tokens"], provider_used=provider)
        if verdict.startswith("pass"):
            self.store.log(of["id"], "review", f"{reviewer['name']} approved the work")
            proj = self.project_root(of)
            if proj and proj["payload"].get("plan") and self.store.get("auto_merge_projects", True):
                try:
                    gitops.merge(self.workspace(self.store.role(of["role_id"])), of["branch"], f"Task #{of['id']}: {of['title']}")
                    self.store.update_task(of["id"], status="done", question="")
                    self.store.log(of["id"], "done", f"{reviewer['name']} reviewed it and it passed, so it was added to "
                                   "the main version (part of a plan you approved)")
                    return
                except RuntimeError as e:
                    self.store.log(of["id"], "error", str(e))
            self.ask_merge(of, f"{reviewer['name']} reviewed it and it passed.")
        elif of["rounds"] >= 2:
            self.ask_merge(of, f"After two rounds {reviewer['name']} still wants changes: {notes or text[:300]}")
        else:
            self.store.log(of["id"], "review", f"{reviewer['name']} asked for changes: {notes or text[:300]}")
            self.store.update_task(of["id"], status="queued", rounds=of["rounds"] + 1,
                                   answer=f"Review: {reviewer['name']} asked for these changes: {notes or text}")

    def ask_merge(self, task, why):
        q = f"{why} Add these changes to the main version?"
        payload = dict(task["payload"], merge=True)
        self.store.update_task(task["id"], status="needs_you", question=q, payload=payload)
        self.store.log(task["id"], "ask", q)

    # Prompts
    def prompt(self, role, task, branch="", switched=""):
        team = "\n".join(f"- {r['name']} ({r['title']}): {r['job']}" for r in self.store.roles()
                         if r["id"] != role["id"]) or "- (nobody else yet)"
        skills = "\n".join(f"- skills/{s['name']}: {s['about']}" for s in self.skills(role)) or "- (none yet)"
        note = f"notes/task-{task['id']}.md"
        history = ""
        if task["answer"].startswith("Review:"):
            history = f"\nYou already did this task once. {task['answer'][len('Review: '):]}\nFix that.\n"
        elif task["answer"].startswith("Teammates:"):
            history = (f"\nYou handed parts of this to teammates earlier. What you reported then:\n{(task['output'] or '')[:2000]}\n"
                       f"\nThey have finished. Their reports:\n{task['answer'][len('Teammates:'):].strip()}\n"
                       "Now finish the task: give the person the actual answer, from their results.\n")
        elif task["answer"].startswith("Chat:"):
            thread = "\n".join(f"- {m['who']}: {m['text'][:1500]}" for m in (task["payload"].get("chat") or [])[-12:])
            history = (f"\nYou worked on this before. What you reported:\n{(task['output'] or '(nothing)')[:3000]}\n"
                       f"\nYour conversation with the person about it:\n{thread}\n"
                       "Reply to their latest message. If it asks for more work, do it (within your access level).\n")
        elif task["answer"]:  # answered, but the earlier session can't be resumed: give the whole story
            history = f"\nEarlier you asked: {task['question']}\nThe person replied: {task['answer']}\n"
        takeover = (f"\nIMPORTANT: {switched}. Read ./{note} first and carry on from where it stopped. "
                    "Don't redo finished steps.\n" if switched else "")
        if os.path.exists(os.path.join(self.workspace(role), note)) and not switched:
            takeover = f"\nThere is a handover note from earlier work on this task: read ./{note} first.\n"
        safety = SAFETY[level(role, self.team_access())]
        lead = ""
        if role["is_lead"]:
            theme = names.theme_hint(*self.name_choice())
            lead = f"""
# You are the Lead
- First check the request has what's needed (which machine, its address, what "done" looks like). Look in what
  the team knows about the setup (below) and the vault list. If something essential is still missing, ask the
  person now (status needs-you) rather than passing on a task that can't succeed.
- A small task: do it yourself, or pass the WHOLE task to the one teammate who fits, which keeps it the same task
  (no new task is made, and their answer comes back on it):
```lighthouse-route
{{"role": "their name", "details": "anything they should know, in a few lines"}}
```
- Bigger work with separate parts: hand each part to the teammate who fits best (lighthouse-task blocks). This
  task then waits for them and you get their results to give the person the final answer.
- If nobody on the team fits a part, propose a hire. The person approves every hire:
```lighthouse-hire
{{"title": "Network Engineer", "job": "one line on what they do", "provider": "claude or codex", "why": "one plain sentence"{', "name": "a name from ' + theme + '"' if theme else ''}}}
```
- Keep the team small. Hire only when it clearly helps.
"""
        self_dir = getattr(self, "repo_dir", "the Lighthouse program folder")
        if task.get("payload", {}).get("last_error"):
            history += f"\nThe last attempt at this task failed: {task['payload']['last_error']}\nTry a different approach.\n"
        project_note = self.project_prompt(task) if "payload" in task else ""
        if not project_note and task.get("kind") == "project":   # a project from before 0.4
            project_note = ("# This is a project\nPlan it: break it into clear tasks and hand each one to the teammate "
                            "who fits best (hire if nobody fits). Do small parts yourself only.\n\n")
        if task.get("payload", {}).get("project") and not project_note:
            project_note = self.step_context(task)
        git = (f"\n- Your work is on its own copy (git branch {branch}) in this folder. Lighthouse saves it and a "
               "teammate reviews it before it joins the main version. Don't switch branches.") if branch else ""
        profile = f"\n# Your profile\n{role['profile'].strip()}\n" if role["profile"].strip() else ""
        brief = self.latest_briefing()
        if brief and time.time() - brief["at"] < 3 * 86400:
            profile += (f"\n# Latest team briefing (from {brief['by']}, "
                        f"{time.strftime('%a %d %b %H:%M', time.localtime(brief['at']))})\n{brief['text'][:1800]}\n")
        extra = (f"\n# From the person (always follow this)\n{role['extra'].strip()}\n" if role["extra"].strip() else "")
        notes = self.setup_notes().strip()
        profile += (f"\n# What the team knows about the person's setup\n{notes[-4000:]}\n" if notes else
                    "\n# What the team knows about the person's setup\n(Nothing yet. Ask for what you need, and save "
                    "lasting facts with lighthouse-fact blocks.)\n")
        keeper = self.keeper_prompt(role, task) if "payload" in task else ""
        return f"""You are {role['name']}, the {role['title']} in a small AI team run by Lighthouse. Your job: {role['job']}.
This folder is your own workspace and is kept between tasks.
{profile}{extra}{keeper}{takeover}
Teammates you can hand work to:
{team}

Your skills (playbooks you wrote on earlier tasks, in ./skills/):
{skills}
Read any that fit before you start, and follow them.
{lead}
{project_note}# {'Project' if task.get('kind') == 'project' else 'Plan part' if task.get('kind') == 'planpart' else 'Task'} #{task['id']}: {task['title']}
{task['details'] or '(no extra details)'}
{history}
# Rules
- {safety}{git}
- You can run commands on this Linux computer yourself: a shell, ssh, curl, scripts, and its network. Do the
  work yourself. Never ask the person to do it for you: no "send me a screenshot", "paste the output", "run this
  command" or "look it up", for anything you could check yourself. Ask only for what you can't get on your own:
  an address, which machine, a decision, or a login. For a login, ask for it to go in the vault (a
  lighthouse-secret block), for example "the Proxmox address, and an API token or SSH login for it in the vault".
- Be useful, not helpless. Before you start, check what you know: your profile, what the team knows about the
  setup (above), your skills and notes, and `lh-keeper list` for logins you can use. If you still lack something
  essential (an address, which machine, a login, a choice only the person can make), ask them: status needs-you
  with clear, numbered questions, all at once, and say what you'll do with the answers. Never guess an address
  or a password, and don't give up with "I couldn't".
- If something fails (a command, a tool, a connection), find out why and try another way. If you still can't,
  tell the person the actual problem in one plain line and what you need from them (status needs-you).
- Use "done" only when you actually did what was asked. If you couldn't, it is needs-you, never done.
- When the person tells you a lasting fact about their setup (a machine's address, what runs where, how things
  are connected; never a password or key), save it for the whole team with one block per fact:
```lighthouse-fact
{{"fact": "Proxmox host: pve1 at 192.168.1.5 (web UI on port 8006)"}}
```
- Never change, stop or restart Lighthouse itself: its program folder ({self_dir}), its data folder ({self.home})
  apart from your own workspace, or the lighthouse service. If you truly need to (for example to fix a bug in
  Lighthouse), stop and ask first (status needs-you) and say it is about Lighthouse itself.
- Keep a handover note in ./{note} up to date as you go: the goal, what is done, what is left, and anything
  the next person needs. If you are interrupted, another AI continues from it.
- When done, if you worked out a reusable way to do something, save it as a skill: create or improve one
  markdown file in ./skills/ named like `verb-noun.md`. Line 1: one sentence saying when to use it. Then
  the steps and any gotchas. Improve an existing skill rather than adding a near-copy.
- To hand work to a teammate, add a block (complete instructions; they cannot see this conversation):
```lighthouse-task
{{"role": "their name", "title": "short title", "details": "full instructions"}}
```
- Talk to the person in plain, simple English, like a helpful colleague. No code, commands, file paths,
  logs or technical jargon in what you say to them, unless they ask for it. Keep it short: what you did,
  what you found, and what happens next.
- Format it so it is easy to scan (it is shown as Markdown): short paragraphs; bullet points for lists;
  numbered steps for anything done in order; a small table when comparing things; **bold** for the one
  thing they must not miss. If you need something from them, say that first.
- End your reply with that short summary, then exactly one status block:
```lighthouse-status
{{"state": "done"}}
```
  Use {{"state": "needs-you", "kind": "question", "question": "..."}} when you need information from them
  (they type an answer), or {{"state": "needs-you", "kind": "approval", "question": "..."}} when you need their OK
  to do something (they approve or decline).
"""

    def resume_prompt(self, task):
        if task["answer"].startswith("Review:"):
            return f"""A teammate reviewed your work on task #{task['id']}. {task['answer'][len('Review: '):]}

Make those fixes in this folder (same branch), update the handover note, and end with a short plain-English
summary and one lighthouse-status block."""
        if task["answer"].startswith("Teammates:"):
            return f"""The teammates you handed work to on task #{task['id']} have finished. Their reports:
{task['answer'][len('Teammates:'):].strip()}

Now finish the task: give the person the actual answer they asked for, built from these results (don't just say
who did what). If something is still missing, say exactly what and ask them (status needs-you). Same rules as
before: plain simple English, easy to scan, and end with one lighthouse-status block."""
        if task["answer"].startswith("Chat:"):
            return f"""The person sent you a message about task #{task['id']}:
{task['answer'][len('Chat: '):]}

Reply to them. If it asks for more work, do it (within your access level), keeping the handover note up to date.
Follow the same rules as before: plain simple English, easy to scan, and end with one lighthouse-status block."""
        return f"""The person replied to your question ("{task['question']}"):
{task['answer']}

Continue task #{task['id']} with that in mind. Follow the same rules as before: keep the handover note up to
date, save or improve skills if you learned something reusable, talk in plain simple English, and end with a
short summary and one lighthouse-status block."""

    # Actions from the UI
    def answer(self, task_id, approve, note="", choice=""):
        task = self.store.task(task_id)
        if not task or task["status"] != "needs_you":
            return False
        if task["kind"] == "project" and task["payload"].get("ask"):
            return self.project_answer(task, approve, note, choice)
        if task["payload"].get("keeper"):
            k = task["payload"]["keeper"]
            payload = {key: val for key, val in task["payload"].items() if key != "keeper"}
            choice = choice or ("once" if approve else "deny")
            role = self.store.role(task["role_id"])
            sid, secret = self.vault.find(k["name"]) if self.vault else (None, None)
            if choice == "deny" or not secret:
                why = "you said no" if choice == "deny" else "it still isn't in the vault"
                self.store.update_task(task_id, status="queued", question="", payload=payload,
                                       answer=f"Declined. You can't use the secret \"{k['name']}\" ({why}). Do without it, or explain what you need.")
                self.store.vault_log(k["name"], role["name"] if role else "?", task_id, "denied")
                self.store.log(task_id, "you", f"Dungeon Keeper: no to {k['name']}")
                return True
            if choice == "always" and role:
                self.vault.grant(sid, role["id"], "always")
            payload["secrets_once"] = sorted(set(payload.get("secrets_once", [])) | {sid})
            self.store.update_task(task_id, status="queued", question="", payload=payload,
                                   answer=f"The person allowed you to use the secret \"{secret['name']}\". It's ready in your commands now.")
            self.store.vault_log(secret["name"], role["name"] if role else "?", task_id, "allowed always" if choice == "always" else "allowed once")
            self.store.log(task_id, "you", f"Dungeon Keeper: {'always' if choice == 'always' else 'once'} for {secret['name']}")
            return True
        if task["payload"].get("retry_ask"):
            payload = {k: v for k, v in task["payload"].items() if k not in ("retry_ask", "attempts")}
            choice = choice or ("retry" if approve else "stop")
            if choice == "stop":
                self.store.update_task(task_id, status="failed", question="", payload=payload)
                self.store.log(task_id, "you", "Stopped")
                return True
            if choice == "stronger":
                payload["stronger"] = True
            self.store.update_task(task_id, status="queued", question="", payload=payload, answer="", session="")
            self.store.log(task_id, "you", "Try again" + (" with a more capable model" if choice == "stronger" else ""))
            return True
        if approve and "lighthouse" in task["question"].lower():
            self.store.update_task(task_id, payload=dict(task["payload"], self_ok=True))
            task = self.store.task(task_id)
        if choice == "reply":   # an answer to a question (not an approval: it never unlocks full access)
            if not note.strip():
                raise ValueError("Type your answer first.")
            text = f"Answer: {note.strip()}"
        else:
            text = ("Approved." if approve else "Declined. Do not do it; wrap up or suggest another way.") \
                + (f" {note.strip()}" if note.strip() else "")
        self.store.log(task_id, "you", text)
        if task["kind"] == "hire":
            if approve:
                self.store.update_task(task_id, status="running", question="")  # naming can take a few seconds
                threading.Thread(target=self._hire_safe, args=(task,), daemon=True).start()
            else:
                self.store.update_task(task_id, status="done", question="", output="Not hired.")
                lead = self.store.role(task["payload"].get("from_role")) or self.store.lead()
                if lead:
                    self.store.add_task(f"Hire declined: {task['payload']['title']}",
                                        "The person declined this hire" + (f": {note}" if note else "")
                                        + ". Carry on with the team you have.", lead["id"], parent_id=task["parent_id"])
        elif task["payload"].get("merge"):
            role = self.store.role(task["role_id"])
            payload = {k: v for k, v in task["payload"].items() if k != "merge"}
            if approve and role:
                try:
                    gitops.merge(self.workspace(role), task["branch"], f"Task #{task_id}: {task['title']}")
                    self.store.update_task(task_id, status="done", question="", payload=payload)
                    self.store.log(task_id, "done", "Changes added to the main version")
                except RuntimeError as e:
                    self.store.update_task(task_id, status="failed", question="", payload=payload, output=str(e))
                    self.store.log(task_id, "error", str(e))
            else:
                self.store.update_task(task_id, status="done", question="", payload=payload)
                self.store.log(task_id, "done", "Changes kept aside, not added to the main version")
        elif task["question"].startswith("Budget reached:"):
            if approve:
                self.store.update_task(task_id, status="queued", question="", answer="", allow_over=1)
            else:
                self.store.update_task(task_id, status="failed", output="Not run: monthly budget reached.")
        else:
            self.store.update_task(task_id, status="queued", answer=text)
        return True

    def _hire_safe(self, task):
        try:
            self.hire(task)
        except Exception as e:
            traceback.print_exc()
            self._fail(task["id"], f"Could not hire: {e}")

    def cancel(self, task_id):
        t = self.store.task(task_id)
        if t and t["kind"] == "project" and t["payload"].get("stage"):
            return self.cancel_project(task_id, "You cancelled it.")
        self.store.update_task(task_id, status="failed", output="Cancelled.")
        self.store.log(task_id, "you", "Cancelled")
        proc = self.procs.get(task_id)
        if proc:
            try:
                os.killpg(proc.pid, 9)
            except OSError:
                proc.kill()

    def retry(self, task_id):
        self.store.update_task(task_id, status="queued", question="", answer="", session="")
        self.store.log(task_id, "you", "Retry")
