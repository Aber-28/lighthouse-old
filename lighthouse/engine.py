"""The engine: one worker per role takes queued tasks, runs them on the role's AI,
saves what it learned as skills, routes hand-offs and stops for your approval."""

import json
import os
import re
import threading
import time
import traceback

from .providers import ProviderError, runner

BLOCK = re.compile(r"```(lighthouse-task|lighthouse-status)\s*\n(.*?)```", re.S)


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "role"


def parse_blocks(text):
    """Returns (clean_text, handoffs, status) from an agent's reply."""
    handoffs, status = [], None
    for kind, body in BLOCK.findall(text or ""):
        try:
            data = json.loads(body)
        except ValueError:
            continue
        if kind == "lighthouse-task" and isinstance(data, dict) and data.get("title"):
            handoffs.append(data)
        elif kind == "lighthouse-status" and isinstance(data, dict):
            status = data
    clean = BLOCK.sub("", text or "").strip()
    return clean, handoffs, status


class Engine:
    def __init__(self, store, home):
        self.store = store
        self.home = home
        self.busy = {}    # role_id -> task_id
        self.procs = {}   # task_id -> running process
        self.lock = threading.Lock()
        self.running = False

    # Folders
    def workspace(self, role):
        ws = os.path.join(self.home, "workspaces", slug(role["name"]))
        os.makedirs(os.path.join(ws, "skills"), exist_ok=True)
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

    # Loop
    def start(self):
        self.store.reset_running()
        self.running = True
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while self.running:
            try:
                self.tick()
            except Exception:
                traceback.print_exc()
            time.sleep(1)

    def tick(self):
        """Start the next queued task for every role that is free."""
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
            self.store.log(task["id"], "error", str(e))
            self.store.update_task(task["id"], status="failed", output=str(e))
        except Exception as e:
            traceback.print_exc()
            self.store.log(task["id"], "error", f"Unexpected error: {e}")
            self.store.update_task(task["id"], status="failed", output=f"Unexpected error: {e}")
        finally:
            with self.lock:
                self.busy.pop(role["id"], None)

    # One task
    def run_task(self, role, task):
        tid = task["id"]
        budget = role["budget"] or 0
        if budget > 0 and not task["allow_over"]:
            spent = self.store.spent_this_month(role["id"])
            if spent >= budget:
                q = f"Budget reached: {role['name']} has used ${spent:.2f} of its ${budget:.2f} monthly budget. Run this task anyway?"
                self.store.log(tid, "budget", q)
                self.store.update_task(tid, status="needs_you", question=q, answer="")
                return

        ws = self.workspace(role)
        before = self._snapshot(role)
        resuming = bool(task["answer"] and task["session"])
        prompt = self.resume_prompt(task) if resuming else self.prompt(role, task)
        self.store.log(tid, "start", f"{role['name']} started on {role['provider']}"
                       + (f" ({role['model']})" if role["model"] else "") + (" (continuing)" if resuming else ""))

        # Safe roles can't run commands that change things. When you approve a request,
        # that one follow-up turn runs with full access so the agent can do what you approved.
        access = role["access"]
        if access != "full" and task["answer"].startswith("Approved"):
            access = "full"
            self.store.log(tid, "access", "You approved, so this turn runs with full access")
        result = runner(role["provider"])(
            prompt, ws, model=role["model"], access=access,
            session=task["session"] if resuming else "",
            on_event=lambda kind, text: self.store.log(tid, kind, text),
            procs=self.procs, key=tid)

        if self.store.task(tid)["status"] == "failed":  # cancelled while running
            return
        text, handoffs, status = parse_blocks(result["text"])
        for h in handoffs:
            target = self.store.role_by_name(str(h.get("role", ""))) or role
            new_id = self.store.add_task(str(h["title"])[:200], str(h.get("details", "")), target["id"], parent_id=tid)
            self.store.log(tid, "handoff", f"Handed task #{new_id} to {target['name']}: {h['title']}")
        for name, mtime in self._snapshot(role).items():
            if name not in before:
                self.store.log(tid, "skill", f"{role['name']} learned skills/{name}")
            elif mtime != before[name]:
                self.store.log(tid, "skill", f"{role['name']} improved skills/{name}")

        state = (status or {}).get("state", "done")
        fields = dict(output=text, session=result["session"] or task["session"],
                      cost=task["cost"] + result["cost"], tokens=task["tokens"] + result["tokens"], answer="")
        if state in ("needs-you", "needs_you", "blocked"):
            q = (status.get("question") or status.get("reason") or "The agent needs your input.").strip()
            self.store.update_task(tid, status="needs_you", question=q, **fields)
            self.store.log(tid, "ask", q)
        else:
            self.store.update_task(tid, status="done", question="", **fields)
            self.store.log(tid, "done", "Finished")

    def prompt(self, role, task):
        team = "\n".join(f"- {r['name']}: {r['job']}" for r in self.store.roles() if r["id"] != role["id"]) or "- (nobody else yet)"
        skills = "\n".join(f"- skills/{s['name']}: {s['about']}" for s in self.skills(role)) or "- (none yet)"
        history = ""
        if task["answer"]:  # answered, but the earlier session is gone: give the agent the whole story
            history = f"\nEarlier you asked: {task['question']}\nThe person replied: {task['answer']}\n"
        safety = ("You are in safe mode: you can read anything and edit files in this folder, but commands that "
                  "change things are blocked. When you need one, or anything risky or irreversible, stop and ask "
                  "(status needs-you), saying exactly what you will run. If the person approves, your next turn "
                  "can run it." if role["access"] != "full" else
                  "You have full access. Still stop and ask (status needs-you) before anything irreversible.")
        return f"""You are {role['name']}, part of a small AI team run by Lighthouse. Your job: {role['job']}.
This folder is your own workspace and is kept between tasks.

Teammates you can hand work to:
{team}

Your skills (playbooks you wrote on earlier tasks, in ./skills/):
{skills}
Read any that fit before you start, and follow them.

# Task #{task['id']}: {task['title']}
{task['details'] or '(no extra details)'}
{history}
# Rules
- {safety}
- When done, if you worked out a reusable way to do something, save it as a skill: create or improve one
  markdown file in ./skills/ named like `verb-noun.md`. Line 1: one sentence saying when to use it. Then
  the steps and any gotchas. Improve an existing skill rather than adding a near-copy.
- To hand work to a teammate, add a block (complete instructions; they cannot see this conversation):
```lighthouse-task
{{"role": "Developer", "title": "short title", "details": "full instructions"}}
```
- End your reply with a short summary for the person, then exactly one status block:
```lighthouse-status
{{"state": "done"}}
```
  Use {{"state": "needs-you", "question": "..."}} when you need their decision or approval to continue.
"""

    def resume_prompt(self, task):
        return f"""The person replied to your question ("{task['question']}"):
{task['answer']}

Continue task #{task['id']} with that in mind. Follow the same rules as before: save or improve skills in
./skills/ if you learned something reusable, and end with a short summary and one lighthouse-status block."""

    # Actions from the UI
    def answer(self, task_id, approve, note=""):
        task = self.store.task(task_id)
        if not task or task["status"] != "needs_you":
            return False
        text = ("Approved." if approve else "Declined. Do not do it; wrap up or suggest another way.") \
            + (f" {note.strip()}" if note.strip() else "")
        if task["question"].startswith("Budget reached:"):
            if approve:
                self.store.update_task(task_id, status="queued", question="", answer="", allow_over=1)
            else:
                self.store.update_task(task_id, status="failed", output="Not run: monthly budget reached.")
        else:
            self.store.update_task(task_id, status="queued", answer=text)
        self.store.log(task_id, "you", text)
        return True

    def cancel(self, task_id):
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
