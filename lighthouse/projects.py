"""Projects: the Lead plans with the team, you approve the plan, then it runs phase by phase.

Life of a project (the project task's payload["stage"]):

    scoping   the Lead decides who should help plan (or writes a small plan straight away)
    gathering teammates write their part of the plan (look-only tasks, kind "planpart")
    merging   the Lead merges the parts into one phased plan (also used for every revision)
    approval  you approve, deny, or ask for changes (which goes back to merging)
    running   steps run phase by phase; a step waits for the steps it depends on
    gate      a phase is done: start the next one? (Settings › Team can turn this question off)
    problem   a step stopped: try again, skip it, or ask the Lead to re-plan
    wrapup    everything is done: keep it in Maintenance for small future work, or close it

Task statuses used here besides the usual ones: "waiting" (a step waiting for another step), "held" (work held
while you've taken over), and for the project itself "paused", "maintenance", "closed" and "cancelled".
"""

import json
import re
import threading
import time
import traceback

MAX_PHASES = 8
MAX_STEPS = 40
OPEN = ("queued", "running", "review", "needs_you", "waiting", "held")
FINISHED = ("done", "failed")

PLAN_FORMAT = """How to write the plan:
- Phases run one after another. Steps inside a phase run at the same time, unless a step lists the steps it
  must wait for in "after".
- Every step goes to one teammate: "owner" is their name (or the job title of a hire you propose). Give each
  step complete instructions: the teammate cannot see this conversation.
- Keep it as small as the goal allows. Put checks (does it work?) in the plan, and say what "done" looks like.
```lighthouse-plan
{"summary": "two or three plain sentences", "phases": [{"name": "Prepare", "goal": "one sentence", "steps": [{"id": "s1", "title": "short title", "owner": "their name", "details": "full instructions", "after": []}]}]}
```
In your reply, explain the plan to the person in plain English: what happens in each phase, who does what, and
anything they should know before approving."""


def steps_of(plan):
    for pi, ph in enumerate(plan.get("phases", [])):
        for st in ph.get("steps", []):
            yield pi, st


class ProjectsMixin:
    """Mixed into Engine. Uses self.store, self.cancel_proc, self.hire_now and friends."""

    # Prompts
    def project_prompt(self, task):
        p = task["payload"]
        stage = p.get("stage", "")
        if task["kind"] == "planpart":
            return ("# You are helping plan a project\nThe Lead is planning the project below and asked for your part. "
                    "Don't do any of the work and don't change anything. Look around only if it helps you plan. "
                    "Write your part of the plan in plain English: the steps in order, who should do each (you or a "
                    "teammate), what each step needs, the risks, and any questions for the person. Keep it short.\n\n")
        if stage == "scoping":
            return ("# This is a new project: plan it first, don't start the work\n"
                    "Nothing starts until the person approves a plan. Choose one:\n"
                    "1. If teammates should help plan (their speciality matters), ask them for their part:\n"
                    "```lighthouse-helpers\n"
                    '{"helpers": [{"role": "their name", "ask": "what to plan, in one or two sentences"}]}\n'
                    "```\n"
                    "2. If the project is small, or you can plan it well alone, write the plan now.\n"
                    "If nobody on the team fits a part, propose a hire (lighthouse-hire block): approving the plan "
                    "approves the hire too. Don't hand out tasks (no lighthouse-task blocks) while planning.\n\n"
                    + PLAN_FORMAT + "\n\n")
        if stage == "merging":
            return "# Write the plan\n" + self._merge_brief(task) + "\n" + PLAN_FORMAT + "\n\n"
        return ""

    def step_context(self, task):
        """What a teammate doing one step of a project should know about the rest of it."""
        proj = self.store.task(task["payload"]["project"])
        if not proj or not proj["payload"].get("plan"):
            return ""
        plan = proj["payload"]["plan"]
        lines = []
        for pi, ph in enumerate(plan["phases"]):
            lines.append(f"Phase {pi + 1}: {ph['name']}" + (f" ({ph['goal']})" if ph.get("goal") else ""))
            for st in ph["steps"]:
                mark = " <- this is you" if st.get("task") == task["id"] else ""
                lines.append(f"  - {st['title']} ({st['owner']}, {self._step_state(st)}){mark}")
        mine = next((st for _, st in steps_of(plan) if st.get("task") == task["id"]), None)
        by_id = {st["id"]: st for _, st in steps_of(plan)}
        earlier = []
        for a in (mine or {}).get("after", []):
            dep = by_id.get(a)
            t = self.store.task(dep["task"]) if dep and dep.get("task") else None
            if t and t["output"]:
                earlier.append(f"## {dep['title']} ({dep['owner']}) reported\n{t['output'][:2000]}")
        if earlier:
            lines.append("\nWhat the steps you waited for reported:\n" + "\n\n".join(earlier))
        return (f"# This task is one step of the project \"{proj['title']}\"\n"
                f"{plan.get('summary', '')}\nThe approved plan:\n" + "\n".join(lines) + "\n"
                "Do only your step. Read handover notes or results from earlier steps if you need them; if something "
                "in the plan looks wrong, say so (status needs-you) rather than going off-plan.\n\n")

    def _merge_brief(self, task):
        p = task["payload"]
        parts = []
        for k in self.store.children(task["id"], kind="planpart"):
            who = self.store.role(k["role_id"])
            parts.append(f"## From {who['name'] if who else 'a teammate'}"
                         + (f" ({who['title']})" if who else "") + f"\n{(k['output'] or '(nothing)').strip()[:4000]}")
        out = []
        if parts and not p.get("plan"):
            out.append("Your teammates sent their parts of the plan. Merge them into one plan that makes sense as a "
                       "whole: put steps in the right order, remove overlaps, and fill any gaps.\n\n" + "\n\n".join(parts))
        if p.get("plan"):
            out.append("The current plan:\n```json\n" + json.dumps(self._plan_for_prompt(task), indent=1)[:6000] + "\n```")
            done = [st["id"] for _, st in steps_of(p["plan"]) if self._step_state(st) == "done"]
            if done:
                out.append("Steps already done (keep their ids; they won't run again): " + ", ".join(done))
        if p.get("feedback"):
            out.append("The person asked for these changes. Revise the plan to match:\n" + p["feedback"])
        if not out:
            out.append("Write the plan.")
        return "\n\n".join(out)

    def _plan_for_prompt(self, task):
        plan = json.loads(json.dumps(task["payload"].get("plan") or {}))
        for _, st in steps_of(plan):
            st.pop("task", None)
            st["state"] = self._step_state(st)
        return plan

    # Reading the Lead's reply
    def parse_project_blocks(self, text):
        from .engine import PROJECT_BLOCK
        plan, helpers = None, []
        for kind, body in PROJECT_BLOCK.findall(text or ""):
            try:
                data = json.loads(body)
            except ValueError:
                continue
            if kind == "lighthouse-plan" and isinstance(data, dict):
                plan = data
            elif kind == "lighthouse-helpers" and isinstance(data, dict):
                helpers = [h for h in data.get("helpers", []) if isinstance(h, dict)]
        return plan, helpers

    def clean_plan(self, raw, hires=()):
        """Checks a plan and fills in what's missing. Returns (plan, problem)."""
        phases = raw.get("phases") if isinstance(raw, dict) else None
        if not isinstance(phases, list) or not phases:
            return None, "The plan has no phases."
        lead = self.store.lead()
        hire_titles = {str(h.get("title", "")).lower() for h in hires}
        seen, plan = [], {"summary": str(raw.get("summary", "")).strip()[:1500], "phases": []}
        count = 0
        for pi, ph in enumerate(phases[:MAX_PHASES]):
            if not isinstance(ph, dict):
                continue
            steps = []
            for si, st in enumerate(ph.get("steps") or []):
                if not isinstance(st, dict) or not str(st.get("title", "")).strip() or count >= MAX_STEPS:
                    continue
                sid = re.sub(r"[^A-Za-z0-9_-]", "", str(st.get("id") or "")) or f"p{pi + 1}s{si + 1}"
                while sid in seen:
                    sid += "x"
                owner = str(st.get("owner", "")).strip()
                role = self.store.role_by_name(owner) or self.role_by_title(owner)
                if role:
                    owner = role["name"]
                elif owner.lower() not in hire_titles:
                    owner = lead["name"] if lead else owner
                after = [a for a in (st.get("after") or []) if isinstance(a, str) and a in seen]
                steps.append({"id": sid, "title": str(st["title"]).strip()[:200], "owner": owner,
                              "details": str(st.get("details", "")).strip()[:6000], "after": after})
                seen.append(sid)
                count += 1
            if steps:
                plan["phases"].append({"name": str(ph.get("name") or f"Phase {pi + 1}").strip()[:80],
                                       "goal": str(ph.get("goal", "")).strip()[:300], "steps": steps})
        if not plan["phases"]:
            return None, "The plan has no steps."
        return plan, ""

    def role_by_title(self, title):
        t = (title or "").strip().lower()
        return next((r for r in self.store.roles() if t and r["title"].lower() == t), None)

    def after_lead_turn(self, task, text, hires, fields):
        """The Lead finished a planning turn. Returns True if it was handled here."""
        p = dict(task["payload"])
        stage = p.get("stage")
        if stage not in ("scoping", "merging"):
            return False
        tid = task["id"]
        lead = self.store.role(task["role_id"])
        plan_raw, helpers = self.parse_project_blocks(fields.get("raw", ""))
        fields = {k: v for k, v in fields.items() if k != "raw"}
        if hires:
            p["hires"] = (p.get("hires") or []) + [
                {"title": str(h["title"]).strip()[:40], "job": str(h.get("job", ""))[:300],
                 "provider": h.get("provider") if h.get("provider") in ("claude", "codex") else "auto",
                 "name": str(h.get("name", ""))[:40], "why": str(h.get("why", ""))[:300]} for h in hires]
        if plan_raw:
            plan, problem = self.clean_plan(plan_raw, p.get("hires") or [])
            if plan:
                return self._ask_approval(tid, p, plan, fields)
            self.store.log(tid, "plan", f"The plan couldn't be used: {problem}")
        if stage == "scoping" and helpers:
            made = 0
            for h in helpers[:6]:
                who = self.store.role_by_name(str(h.get("role", ""))) or self.role_by_title(str(h.get("role", "")))
                if not who or (lead and who["id"] == lead["id"]):
                    continue
                ask = str(h.get("ask", "")).strip()[:1000] or "Your part of the plan."
                kid = self.store.add_task(f"Plan part: {task['title']}"[:200],
                                          f"Project: {task['title']}\n{task['details']}\n\nThe Lead asks you: {ask}",
                                          who["id"], parent_id=tid, kind="planpart", payload={"project": tid})
                self.store.log(tid, "handoff", f"Asked {who['name']} for their part of the plan (task #{kid})")
                made += 1
            if made:
                p["stage"] = "gathering"
                self.store.update_task(tid, status="active", question="", payload=p, **fields)
                return True
        q = (f"{lead['name'] if lead else 'The Lead'} didn't come back with a plan this time. Ask again?")
        p["ask"] = "lead_failed"
        self.store.update_task(tid, status="needs_you", question=q, payload=p, **fields)
        self.store.log(tid, "ask", q)
        return True

    def _ask_approval(self, tid, p, plan, fields):
        p.update(plan=self._carry_tasks(p.get("plan"), plan), plan_v=int(p.get("plan_v", 0)) + 1,
                 stage="approval", ask="plan", feedback="")
        n = sum(1 for _ in steps_of(plan))
        hires = p.get("hires") or []
        q = (f"**Plan {'v' + str(p['plan_v']) if p['plan_v'] > 1 else ''} ready:** {len(plan['phases'])} "
             f"phase{'s' if len(plan['phases']) != 1 else ''}, {n} step{'s' if n != 1 else ''}."
             .replace("Plan  ready", "Plan ready")
             + (f" Approving also hires: {', '.join(h['title'] for h in hires)}." if hires else "")
             + (f"\n\n{plan['summary']}" if plan["summary"] else ""))
        self.store.update_task(tid, status="needs_you", question=q, payload=p, **fields)
        self.store.log(tid, "plan", f"Plan v{p['plan_v']} is ready for you to approve")
        return True

    def _carry_tasks(self, old, new):
        """Keeps the link to finished work when a step keeps its id in a revised plan."""
        if not old:
            return new
        done = {st["id"]: st.get("task") for _, st in steps_of(old) if self._step_state(st) in ("done", "skipped")}
        skipped = {st["id"] for _, st in steps_of(old) if st.get("skipped")}
        for _, st in steps_of(new):
            if st["id"] in done:
                st["task"] = done[st["id"]]
                if st["id"] in skipped:
                    st["skipped"] = True
        return new

    def _step_state(self, st):
        if st.get("skipped"):
            return "skipped"
        if not st.get("task"):
            return "not started"
        t = self.store.task(st["task"])
        return t["status"] if t else "not started"

    # Your answers
    def project_answer(self, task, approve, note, choice):
        """Handles a project question. Returns True if it was one."""
        p = dict(task["payload"])
        ask = p.get("ask")
        if task["kind"] != "project" or not ask:
            return False
        tid = task["id"]
        note = (note or "").strip()
        choice = choice or ("approve" if approve else "deny")
        if choice in ("other", "change"):
            if not note:
                raise ValueError("Write what you'd like changed.")
            p.pop("ask", None)
            return self.revise(tid, note, p=p)
        p.pop("ask", None)
        if ask == "plan":
            if choice in ("deny", "no", "cancel"):
                self.store.update_task(tid, payload=p)
                return self.cancel_project(tid, "You turned the plan down" + (f": {note}" if note else "."))
            p["stage"] = "starting"
            self.store.update_task(tid, status="active", question="", payload=p)
            self.store.log(tid, "you", f"Plan v{p.get('plan_v', 1)} approved" + (f": {note}" if note else ""))
            threading.Thread(target=self._start_plan_safe, args=(tid,), daemon=True).start()
            return True
        if ask == "gate":
            if choice == "pause":
                self.store.update_task(tid, payload=p)
                return self.takeover(tid, note or "Paused before the next phase.")
            p["phase"] = int(p.get("phase", 0)) + 1
            p["stage"] = "running"
            self.store.update_task(tid, status="active", question="", payload=p)
            name = p["plan"]["phases"][p["phase"]]["name"] if p["phase"] < len(p["plan"]["phases"]) else ""
            self.store.log(tid, "you", f"Start phase {p['phase'] + 1}: {name}")
            return True
        if ask == "problem":
            failed = [st for _, st in steps_of(p["plan"]) if self._step_state(st) == "failed"]
            if choice == "skip":
                for st in failed:
                    st["skipped"] = True
                self.store.log(tid, "you", "Skip the stopped step" + ("s" if len(failed) > 1 else "") + " and carry on")
            else:
                for st in failed:
                    self.store.update_task(st["task"], status="queued", question="", answer="", session="",
                                           output="")
                    self.store.log(st["task"], "you", "Try again")
                self.store.log(tid, "you", "Try the stopped step again")
            p["stage"] = "running"
            self.store.update_task(tid, status="active", question="", payload=p)
            return True
        if ask == "wrapup":
            closing = choice == "close"
            p["stage"] = "closed" if closing else "maintenance"
            self.store.update_task(tid, status=p["stage"], question="", payload=p)
            self.store.log(tid, "you", "Project closed" if closing else "Project moved to Maintenance")
            return True
        if ask == "lead_failed":
            if choice in ("deny", "cancel", "stop"):
                self.store.update_task(tid, payload=p)
                return self.cancel_project(tid, "Cancelled.")
            if note:
                p["feedback"] = note
            self.store.update_task(tid, status="queued", question="", answer="", session="", payload=p)
            self.store.log(tid, "you", "Ask the Lead again")
            return True
        return False

    def revise(self, tid, note, p=None, title=None, details=None):
        """Sends the plan back to the Lead with your changes."""
        task = self.store.task(tid)
        p = dict(p if p is not None else task["payload"])
        p.pop("ask", None)
        p.update(stage="merging", feedback=note.strip()[:4000])
        changes = {}
        if title is not None and title.strip():
            changes["title"] = title.strip()[:200]
        if details is not None:
            changes["details"] = details.strip()
        lead = self.store.lead()
        if lead and task["role_id"] != lead["id"]:
            changes["role_id"] = lead["id"]
        self.store.update_task(tid, status="queued", question="", answer="", session="", payload=p, **changes)
        self.store.log(tid, "you", f"Asked the Lead to change the plan: {note[:300]}")
        return True

    _starting = set()

    def _start_plan_safe(self, tid):
        if tid in self._starting:
            return
        self._starting.add(tid)
        try:
            self.start_plan(tid)
        except Exception as e:
            traceback.print_exc()
            task = self.store.task(tid)
            p = dict(task["payload"], ask="lead_failed", stage="merging")
            q = f"Lighthouse couldn't start the plan ({e}). Ask the Lead again?"
            self.store.update_task(tid, status="needs_you", question=q, payload=p)
        finally:
            self._starting.discard(tid)

    def start_plan(self, tid):
        """After you approve: hire anyone the plan needs, cancel work the new plan replaced, then start."""
        task = self.store.task(tid)
        p = dict(task["payload"])
        lead = self.store.role(task["role_id"]) or self.store.lead()
        for h in p.pop("hires", None) or []:
            rid = self.hire_now(h, lead)
            role = self.store.role(rid)
            for _, st in steps_of(p["plan"]):
                if st["owner"].lower() == h["title"].lower():
                    st["owner"] = role["name"]
            self.store.log(tid, "hire", f"Hired {role['name']} as {role['title']}")
        keep = {st.get("task") for _, st in steps_of(p["plan"]) if st.get("task")}
        for k in self.store.descendants(tid):
            if k["id"] not in keep and k["status"] in ("queued", "waiting", "held", "needs_you") and k["kind"] != "planpart":
                self.store.update_task(k["id"], status="failed", question="", output="Replaced by the new plan.")
                self.store.log(k["id"], "you", "Replaced by the new plan")
        p["phase"] = 0
        for i, ph in enumerate(p["plan"]["phases"]):
            if any(self._step_state(st) not in ("done", "skipped") for st in ph["steps"]):
                p["phase"] = i
                break
        else:
            p["phase"] = len(p["plan"]["phases"])
        p["stage"] = "running"
        p.pop("paused", None)
        self.store.update_task(tid, status="active", question="", payload=p)
        self.store.log(tid, "plan", f"Phase {p['phase'] + 1} started" if p["phase"] < len(p["plan"]["phases"]) else "Plan started")

    # Keeping projects moving (called every few seconds)
    def project_tick(self):
        for proj in self.store.projects(("active",)):
            try:
                self._tick_one(self.store.task(proj["id"]))
            except Exception:
                traceback.print_exc()

    def _tick_one(self, proj):
        p = dict(proj["payload"])
        stage = p.get("stage")
        tid = proj["id"]
        if not stage:   # projects from before 0.4: finish when all their tasks have
            kids = self.store.descendants(tid)
            if kids and all(k["status"] in FINISHED for k in kids):
                done = sum(k["status"] == "done" for k in kids)
                self.store.update_task(tid, status="done")
                self.store.log(tid, "done", f"Project finished: {done} of {len(kids)} tasks done")
            return
        if stage == "gathering":
            parts = self.store.children(tid, kind="planpart")
            if all(k["status"] in FINISHED for k in parts):
                p["stage"] = "merging"
                lead = self.store.lead()
                self.store.update_task(tid, status="queued", answer="", session="", payload=p,
                                       **({"role_id": lead["id"]} if lead else {}))
                self.store.log(tid, "plan", "All plan parts are in. The Lead is merging them into one plan")
            return
        if stage == "starting" and tid not in self._starting:   # Lighthouse restarted while it was starting
            threading.Thread(target=self._start_plan_safe, args=(tid,), daemon=True).start()
            return
        if stage != "running":
            return
        phases = p["plan"]["phases"]
        i = int(p.get("phase", 0))
        if i >= len(phases):
            return self._wrapup(tid, p)
        changed = False
        by_id = {st["id"]: st for _, st in steps_of(p["plan"])}
        for st in phases[i]["steps"]:
            if not st.get("task") and not st.get("skipped"):
                st["task"] = self._make_step_task(proj, st)
                changed = True
        for st in phases[i]["steps"]:
            t = self.store.task(st["task"]) if st.get("task") else None
            if t and t["status"] == "waiting" and not t["payload"].get("waiting_for"):
                deps = [self._step_state(by_id[a]) for a in st["after"] if a in by_id]
                if all(d in ("done", "skipped") for d in deps):
                    self.store.update_task(t["id"], status="queued")
                    self.store.log(t["id"], "start", "The steps it was waiting for are done")
        if changed:
            self.store.update_task(tid, payload=p)
        states = {st["id"]: self._step_state(st) for st in phases[i]["steps"]}
        failed = [st for st in phases[i]["steps"] if states[st["id"]] == "failed"]
        if failed:
            st = failed[0]
            t = self.store.task(st["task"])
            why = (t["output"] or "").strip().splitlines()[0][:300] if t and t["output"] else "no reason given"
            p.update(stage="problem", ask="problem")
            q = (f"Step **{st['title']}** ({st['owner']}) stopped: {why}\n\n"
                 "Try it again, skip it and carry on, or tell the Lead what to change.")
            self.store.update_task(tid, status="needs_you", question=q, payload=p)
            self.store.log(tid, "ask", f"Step \"{st['title']}\" stopped. Asked you what to do")
            return
        busy = any(k["status"] in OPEN for st in phases[i]["steps"] if st.get("task")
                   for k in [self.store.task(st["task"])] + self.store.descendants(st["task"]))
        if busy or not all(s in ("done", "skipped") for s in states.values()):
            return
        self.store.log(tid, "done", f"Phase {i + 1} done: {phases[i]['name']}")
        if i + 1 >= len(phases):
            return self._wrapup(tid, p)
        nxt = phases[i + 1]
        if self.store.get("phase_gate", True):
            p.update(stage="gate", ask="gate")
            q = (f"Phase {i + 1} (**{phases[i]['name']}**) is done. Next is phase {i + 2}: **{nxt['name']}**"
                 + (f", to {nxt['goal'][0].lower() + nxt['goal'][1:].rstrip('.!')}" if nxt.get("goal") else "") + ". Start it?")
            self.store.update_task(tid, status="needs_you", question=q, payload=p)
            self.store.log(tid, "ask", f"Asked you to start phase {i + 2}")
        else:
            p["phase"] = i + 1
            self.store.update_task(tid, payload=p)
            self.store.log(tid, "plan", f"Phase {i + 2} started: {nxt['name']}")

    def _make_step_task(self, proj, st):
        role = self.store.role_by_name(st["owner"]) or self.role_by_title(st["owner"]) or self.store.lead()
        by_id = {s["id"]: s for _, s in steps_of(proj["payload"]["plan"])}
        waiting = any(self._step_state(by_id[a]) not in ("done", "skipped") for a in st["after"] if a in by_id)
        details = (f"{st['details']}\n\nThis is a step in the project \"{proj['title']}\" "
                   f"(phase plan approved by the person).")
        kid = self.store.add_task(st["title"], details, role["id"] if role else None, parent_id=proj["id"],
                                  payload={"project": proj["id"], "step": st["id"]},
                                  status="waiting" if waiting else "queued")
        self.store.log(proj["id"], "handoff", f"Gave \"{st['title']}\" to {role['name'] if role else 'nobody'} (task #{kid})")
        self.store.log(kid, "start", "Waiting for earlier steps" if waiting else "Ready to start")
        return kid

    def _wrapup(self, tid, p):
        n = sum(1 for _, st in steps_of(p["plan"]) if self._step_state(st) == "done")
        p.update(stage="wrapup", ask="wrapup")
        q = (f"Every phase is done ({n} step{'s' if n != 1 else ''} finished). Keep the project in **Maintenance** "
             "for small changes later, or **close** it?")
        self.store.update_task(tid, status="needs_you", question=q, payload=p)
        self.store.log(tid, "done", "All phases done")

    # Taking over
    def takeover(self, tid, reason=""):
        """You take the wheel: every task in the project stops and waits, and running ones are stopped."""
        proj = self.store.task(tid)
        if not proj or proj["kind"] != "project" or proj["status"] in ("paused", "closed", "cancelled"):
            return False
        p = dict(proj["payload"])
        p["paused"] = {"reason": reason.strip()[:1000], "at": time.time(), "status": proj["status"],
                       "stage": p.get("stage", ""), "question": proj["question"], "ask": p.get("ask", "")}
        p.pop("ask", None)
        held = 0
        for k in self.store.descendants(tid):
            if k["status"] in ("queued", "waiting", "running", "review"):
                if k["status"] in ("running", "review"):
                    self.stop_process(k["id"])
                self.store.update_task(k["id"], status="held")
                self.store.log(k["id"], "you", "On hold: you took over the project")
                held += 1
        if proj["status"] == "running":
            self.stop_process(tid)
        self.store.update_task(tid, status="paused", question="", payload=p)
        self.store.log(tid, "you", "You took over. Everything is on hold" + (f": {reason}" if reason else "")
                       + (f" ({held} task{'s' if held != 1 else ''} held)" if held else ""))
        return True

    def resume(self, tid):
        proj = self.store.task(tid)
        if not proj or proj["status"] != "paused":
            return False
        p = dict(proj["payload"])
        before = p.pop("paused", {}) or {}
        self._release(tid)
        status = before.get("status") or "active"
        if status == "running":
            status = "queued"
        if before.get("ask"):
            p["ask"] = before["ask"]
        p["stage"] = before.get("stage") or p.get("stage")
        self.store.update_task(tid, status=status, question=before.get("question", ""), payload=p)
        self.store.log(tid, "you", "Back to the team: work continues")
        return True

    def _release(self, tid):
        for k in self.store.descendants(tid):
            if k["status"] == "held":
                t = self.store.task(k["id"])
                waits = t["payload"].get("step") or t["payload"].get("waiting_for")
                self.store.update_task(k["id"], status="waiting" if waits else "queued")
                self.store.log(k["id"], "you", "Released: work continues")

    def change_project(self, tid, note, title=None, details=None):
        """While you have taken over: new directions or a new description; the Lead revises the plan."""
        proj = self.store.task(tid)
        if not proj or proj["kind"] != "project":
            return False
        p = dict(proj["payload"])
        p.pop("paused", None)
        if p.get("stage") in ("scoping", "gathering") and not p.get("plan"):
            p["stage"] = "scoping"
            if note:
                p["feedback"] = note
            self.store.update_task(tid, status="queued", question="", answer="", session="", payload=p,
                                   **({"title": title.strip()[:200]} if title and title.strip() else {}),
                                   **({"details": details.strip()} if details is not None else {}))
            self.store.log(tid, "you", "Changed the project; the Lead starts planning again")
            return True
        what = note or "I changed the project's description. Update the plan to match."
        return self.revise(tid, what, p=p, title=title, details=details)

    def cancel_project(self, tid, why="Cancelled."):
        proj = self.store.task(tid)
        if not proj:
            return False
        for k in self.store.descendants(tid):
            if k["status"] in OPEN:
                self.stop_process(k["id"])
                self.store.update_task(k["id"], status="failed", question="", output="Cancelled with the project.")
        self.stop_process(tid)
        p = dict(proj["payload"], stage="cancelled")
        p.pop("ask", None)
        self.store.update_task(tid, status="cancelled", question="", payload=p, output=why)
        self.store.log(tid, "you", f"Project cancelled. {why}")
        return True

    def set_project_state(self, tid, state):
        """Maintenance, closed, or back to running from maintenance."""
        proj = self.store.task(tid)
        if not proj or proj["kind"] != "project" or state not in ("maintenance", "closed"):
            return False
        p = dict(proj["payload"], stage=state)
        p.pop("ask", None)
        self.store.update_task(tid, status=state, question="", payload=p)
        self.store.log(tid, "you", "Project closed" if state == "closed" else "Project moved to Maintenance")
        return True

    # What the project page shows
    def project_view(self, tid):
        proj = self.store.task(tid)
        if not proj or proj["kind"] != "project":
            return None
        kids = [self.store.task(k["id"]) for k in self.store.descendants(tid)]
        p = proj["payload"]
        plan = json.loads(json.dumps(p.get("plan") or {}))
        for _, st in steps_of(plan):
            st["state"] = self._step_state(st)
        ids = [tid] + [k["id"] for k in kids]
        timeline = self.store.logs_for(ids, limit=400)
        return {"project": {k: proj[k] for k in ("id", "title", "details", "status", "question", "role_id",
                                                 "created", "updated", "output")},
                "stage": p.get("stage", ""), "ask": p.get("ask", ""), "plan": plan, "plan_v": p.get("plan_v", 0),
                "phase": p.get("phase", 0), "paused": p.get("paused"), "hires": p.get("hires") or [],
                "tasks": [{k: t[k] for k in ("id", "title", "role_id", "status", "kind", "parent_id", "cost",
                                             "updated", "created")} | {"step": t["payload"].get("step", "")}
                          for t in kids],
                "timeline": timeline}
