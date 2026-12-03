"""End-to-end tests with the pretend AI.  Run: python3 -m unittest discover tests"""

import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from http.server import ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["LIGHTHOUSE_MOCK"] = "1"
os.environ["LIGHTHOUSE_MOCK_DELAY"] = "0.05"

from lighthouse.engine import parse_blocks  # noqa: E402
from lighthouse.server import App, make_handler  # noqa: E402


class LighthouseTest(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.app = App(self.home)
        self.app.engine.retry_pause = 0
        self.app.engine.start()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.app))
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.app.engine.keeper.url = self.base + "/api/keeper"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.app.engine.running = False
        self.httpd.shutdown()
        shutil.rmtree(self.home, ignore_errors=True)

    def call(self, path, body=None, headers=None, expect=None):
        h = {"Content-Type": "application/json", "X-Lighthouse": "1", "Authorization": f"Bearer {self.app.token}",
             **(headers or {})}
        req = urllib.request.Request(self.base + path, data=None if body is None else json.dumps(body).encode(),
                                     headers=h)
        if expect:
            with self.assertRaises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(req)
            self.assertEqual(e.exception.code, expect)
            return None
        with urllib.request.urlopen(req) as r:
            return json.loads(r.read())

    def wait(self, tid, status, secs=8):
        end = time.time() + secs
        while time.time() < end:
            t = self.call(f"/api/tasks/{tid}")
            if t["status"] == status:
                return t
            time.sleep(0.1)
        self.fail(f"task {tid} stayed {t['status']}, wanted {status}")

    def role(self, name):
        return next(r for r in self.call("/api/state")["roles"] if r["name"] == name)

    def role_by_title(self, title):
        return next((r for r in self.call("/api/state")["roles"] if r["title"] == title), None)

    def test_task_runs_and_learns_a_skill(self):
        rid = self.role("Researcher")["id"]
        tid = self.call("/api/tasks", {"title": "Summarise logs", "role_id": rid})["id"]
        t = self.wait(tid, "done")
        self.assertEqual(t["output"], "All done.")
        self.assertTrue(any(l["kind"] == "skill" and "learned" in l["text"] for l in t["log"]))
        state = self.call("/api/state")
        self.assertEqual(state["skills"][0]["name"], "mock-procedure.md")
        self.assertGreater(self.role("Researcher")["spent"], 0)
        skill = self.call(f"/api/skill?role={rid}&name=mock-procedure.md")
        self.assertIn("Use when testing", skill["content"])

    def test_approval_round_trip(self):
        rid = self.role("Ops")["id"]
        tid = self.call("/api/tasks", {"title": "ask-me before restarting", "role_id": rid})["id"]
        t = self.wait(tid, "needs_you")
        self.assertEqual(t["question"], "Restart the backup container?")
        self.call(f"/api/tasks/{tid}/answer", {"approve": True, "note": "go ahead"})
        t = self.wait(tid, "done")
        self.assertTrue(any(l["kind"] == "you" and "Approved" in l["text"] for l in t["log"]))

    def test_handoff_goes_to_named_role(self):
        tid = self.call("/api/tasks", {"title": "hand-off the script", "role_id": self.role("Researcher")["id"]})["id"]
        self.wait(tid, "waiting")   # it waits for the teammate instead of saying "done" with nothing
        child = next(t for t in self.call("/api/state")["tasks"] if t["parent_id"] == tid)
        self.assertEqual(child["role_id"], self.role("Developer")["id"])
        self.wait(child["id"], "done")
        t = self.wait(tid, "done", secs=10)   # then the answer comes back on the task you made
        self.assertEqual(t["output"], "Here is the answer: the script is written.")

    def test_question_gets_a_typed_answer(self):
        tid = self.call("/api/tasks", {"title": "ask-me where it is", "role_id": self.role("Ops")["id"]})["id"]
        t = self.wait(tid, "needs_you")
        self.assertEqual(t["payload"]["ask_kind"], "question")
        self.call(f"/api/tasks/{tid}/answer", {"choice": "reply", "approve": True}, expect=400)   # needs an answer
        self.call(f"/api/tasks/{tid}/answer", {"choice": "reply", "approve": True, "note": "pve1 at 192.168.1.5"})
        t = self.wait(tid, "done")
        self.assertTrue(any(l["text"] == "Answer: pve1 at 192.168.1.5" for l in t["log"]))

    def test_self_test_runs_a_command(self):
        from lighthouse import providers
        r = providers.self_test("claude", "full")
        self.assertTrue(r["ok"], r)

    def test_route_keeps_the_same_task(self):
        tid = self.call("/api/tasks", {"title": "route-me: disk space", "role_id": self.role("Researcher")["id"]})["id"]
        t = self.wait(tid, "done", secs=10)
        self.assertEqual(t["role_id"], self.role("Ops")["id"])
        self.assertIn("Check it on the box.", t["details"])
        self.assertFalse([x for x in self.call("/api/state")["tasks"] if x["parent_id"] == tid])   # no extra task
        self.assertTrue(any("passed this task to Ops" in l["text"] for l in t["log"]))

    def test_agents_remember_setup_facts(self):
        tid = self.call("/api/tasks", {"title": "fact-me", "role_id": self.role("Researcher")["id"]})["id"]
        self.wait(tid, "done")
        tid = self.call("/api/tasks", {"title": "fact-me again", "role_id": self.role("Ops")["id"]})["id"]
        self.wait(tid, "done")
        notes = self.call("/api/state")["setup"]["setup_notes"]
        self.assertEqual(notes, "- Proxmox host: pve1 at 192.168.1.5")   # once, not twice
        prompt = self.app.engine.prompt(self.app.store.role(self.role("Developer")["id"]), self.app.store.task(tid))
        self.assertIn("pve1 at 192.168.1.5", prompt)

    def test_budget_holds_task_until_approved(self):
        r = self.role("Ops")
        self.call("/api/roles", {**r, "budget": 0.005})
        first = self.call("/api/tasks", {"title": "one", "role_id": r["id"]})["id"]
        self.wait(first, "done")  # spends 0.01, over the 0.005 budget
        second = self.call("/api/tasks", {"title": "two", "role_id": r["id"]})["id"]
        t = self.wait(second, "needs_you")
        self.assertTrue(t["question"].startswith("Budget reached:"))
        self.call(f"/api/tasks/{second}/answer", {"approve": True})
        self.wait(second, "done")

    def test_failure_and_retry(self):
        self.call("/api/settings", {"max_attempts": 2})
        tid = self.call("/api/tasks", {"title": "fail-me", "role_id": self.role("Developer")["id"]})["id"]
        t = self.wait(tid, "needs_you")
        self.assertTrue(t["payload"]["retry_ask"])
        self.assertEqual(sum(l["kind"] == "retry" for l in t["log"]), 1)
        self.call(f"/api/tasks/{tid}/answer", {"choice": "stronger", "approve": True})
        t = self.wait(tid, "needs_you")
        self.assertTrue(t["payload"]["stronger"])
        self.call(f"/api/tasks/{tid}/answer", {"choice": "stop"})
        self.wait(tid, "failed")

    def test_stuck_agent_is_stopped(self):
        tid = self.call("/api/tasks", {"title": "loop-me", "role_id": self.role("Researcher")["id"]})["id"]
        t = self.wait(tid, "done")
        self.assertTrue(any(l["kind"] == "stuck" for l in t["log"]))
        self.assertTrue(any(l["kind"] == "retry" for l in t["log"]))

    def test_sign_in_lockout(self):
        from lighthouse import server
        server.FAILS.clear()
        server.FAILS["1.2.3.4"] = [time.time()] * 5
        h = type("H", (), {"client_address": ("1.2.3.4", 0)})()
        self.assertGreater(server.make_handler(self.app)._locked(h), 0)
        h2 = type("H", (), {"client_address": ("5.6.7.8", 0)})()
        self.assertEqual(server.make_handler(self.app)._locked(h2), 0)
        server.FAILS.clear()

    def test_rollback_script(self):
        import json
        import subprocess
        repo = tempfile.mkdtemp()
        g = lambda *a: subprocess.run(["git", "-C", repo, "-c", "user.email=t@t", "-c", "user.name=t", *a],  # noqa: E731
                                      capture_output=True, text=True, check=True).stdout.strip()
        g("init", "-q"); os.makedirs(os.path.join(repo, "bin"))
        shutil.copy(os.path.join(os.path.dirname(__file__), "..", "bin", "lighthouse"), os.path.join(repo, "bin"))
        g("add", "-A"); g("commit", "-qm", "good"); good = g("rev-parse", "HEAD")
        with open(os.path.join(repo, "broken.txt"), "w") as f:
            f.write("x")
        g("add", "-A"); g("commit", "-qm", "bad")
        home = tempfile.mkdtemp()
        with open(os.path.join(home, "update.json"), "w") as f:
            json.dump({"from": good, "from_version": "0.2.7", "starts": 3}, f)
        subprocess.run([sys.executable, os.path.join(repo, "bin", "lighthouse"), "start"], env={**os.environ, "LIGHTHOUSE_HOME": home},
                       capture_output=True, timeout=30)
        self.assertEqual(g("rev-parse", "HEAD"), good)
        self.assertTrue(os.path.exists(os.path.join(home, "rolled-back.json")))
        shutil.rmtree(repo, ignore_errors=True); shutil.rmtree(home, ignore_errors=True)

    def test_post_needs_custom_header_and_local_host(self):
        req = urllib.request.Request(self.base + "/api/tasks", data=b"{}", headers={"Content-Type": "application/json"})
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req)
        self.assertEqual(e.exception.code, 403)
        req = urllib.request.Request(self.base + "/api/state", headers={"Host": "evil.example"})
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req)
        self.assertEqual(e.exception.code, 403)

    def test_role_validation(self):
        with self.assertRaises(urllib.error.HTTPError) as e:
            self.call("/api/roles", {"title": "X", "provider": "gpt"})
        self.assertEqual(e.exception.code, 400)
        with self.assertRaises(urllib.error.HTTPError) as e:
            self.call("/api/roles", {"name": "No title"})
        self.assertEqual(e.exception.code, 400)
        rid = self.call("/api/roles", {"title": "Writer", "job": "Writes", "provider": "codex"})["id"]
        self.assertEqual(self.role("Writer")["id"], rid)

    def test_themed_names(self):
        self.call("/api/settings", {"name_themes": ["greek", "marvel", "nonsense"], "name_customs": ["F1 drivers", "", "a", "b", "c"], "rename": "always"})
        st = self.call("/api/state")["setup"]
        self.assertEqual(st["name_themes"], ["greek", "marvel"])
        self.assertEqual(st["name_customs"], ["F1 drivers", "a", "b"])
        end = time.time() + 5
        while time.time() < end and self.role_by_title("Researcher")["name"] == "Researcher":
            time.sleep(0.1)
        r = self.role_by_title("Researcher")
        self.assertNotEqual(r["name"], "Researcher")
        self.assertEqual(r["title"], "Researcher")
        rid = self.call("/api/roles", {"title": "Tester", "job": "Tests things"})["id"]
        self.assertNotEqual(next(x for x in self.call("/api/state")["roles"] if x["id"] == rid)["name"], "Tester")
        names = [x["name"].lower() for x in self.call("/api/state")["roles"]]
        self.assertEqual(len(names), len(set(names)))

    def test_lead_hire(self):
        lead = self.role("Lead")
        tid = self.call("/api/tasks", {"title": "hire-someone for the network", "role_id": lead["id"]})["id"]
        self.wait(tid, "done")
        hire = next(t for t in self.call("/api/state")["tasks"] if t["kind"] == "hire")
        self.assertEqual(hire["status"], "needs_you")
        self.call(f"/api/tasks/{hire['id']}/answer", {"approve": True})
        self.wait(hire["id"], "done")
        self.assertTrue(self.role_by_title("Network Engineer"))
        self.assertTrue(any(t["title"].endswith("has joined") for t in self.call("/api/state")["tasks"]))

    def test_switches_ai_on_usage_limit(self):
        tid = self.call("/api/tasks", {"title": "limit-me please", "role_id": self.role("Researcher")["id"]})["id"]
        t = self.wait(tid, "done")
        self.assertTrue(any(l["kind"] == "switch" for l in t["log"]))
        self.assertEqual(t["provider_used"], "codex")
        self.assertTrue(self.call("/api/state")["providers"]["claude"]["limited_until"])
        self.assertEqual(self.call("/api/state")["providers"]["claude"]["usage"]["session"]["pct"], 100)

    def test_usage_shows_blocked(self):
        from lighthouse import providers
        providers.USAGE.pop("claude", None)
        providers.note_usage("claude", {"pct": 10.0, "resets": None})
        providers.read_claude_usage({"rate_limit_info": {"status": "rejected", "rateLimitType": "five_hour",
                                                         "resetsAt": 1900000000}})
        self.assertEqual(providers.USAGE["claude"]["session"], {"pct": 100.0, "resets": 1900000000})
        providers.note_limit_hit("claude", "Claude AI usage limit reached|1900000123")
        self.assertEqual(providers.USAGE["claude"]["session"]["resets"], 1900000123)
        providers.note_limit_hit("claude", "You've hit your weekly limit")
        week = providers.USAGE["claude"]["week"]
        self.assertEqual(week["pct"], 100.0)
        self.assertGreater(week["resets"], time.time())   # never stuck at 100% for good

    # Projects
    def project(self, pid):
        return self.call(f"/api/projects/{pid}")

    def wait_project(self, pid, status, stage=None, secs=15):
        end = time.time() + secs
        while time.time() < end:
            v = self.project(pid)
            if v["project"]["status"] == status and (stage is None or v["stage"] == stage):
                return v
            time.sleep(0.1)
        self.fail(f"project {pid} is {v['project']['status']}/{v['stage']}, wanted {status}/{stage}")

    def test_project_plan_phases_and_wrapup(self):
        pid = self.call("/api/tasks", {"title": "Back up the NAS", "kind": "project"})["id"]
        v = self.wait_project(pid, "needs_you", "approval")
        self.assertEqual(v["ask"], "plan")
        self.assertEqual([len(ph["steps"]) for ph in v["plan"]["phases"]], [2, 1])
        self.assertFalse(v["tasks"])   # nothing starts before you approve
        self.call(f"/api/tasks/{pid}/answer", {"approve": False, "choice": "other"}, expect=400)   # needs a note
        self.call(f"/api/tasks/{pid}/answer", {"approve": False, "choice": "other", "note": "Write it up twice"})
        v = self.wait_project(pid, "needs_you", "approval")
        self.assertEqual(v["plan_v"], 2)
        self.assertEqual(v["plan"]["phases"][1]["steps"][0]["title"], "Write it up again")
        self.call(f"/api/tasks/{pid}/answer", {"approve": True})
        v = self.wait_project(pid, "needs_you", "gate")
        self.assertEqual([st["state"] for st in v["plan"]["phases"][0]["steps"]], ["done", "done"])
        self.assertEqual(len(v["tasks"]), 2)   # phase 2 hasn't started
        s1, s2 = (self.call(f"/api/tasks/{st['task']}") for st in v["plan"]["phases"][0]["steps"])
        self.assertLess(s1["updated"], min(l["ts"] for l in s2["log"] if l["kind"] == "start" and "working" in l["text"]))
        self.call(f"/api/tasks/{pid}/answer", {"approve": True, "choice": "start"})
        v = self.wait_project(pid, "needs_you", "wrapup")
        self.call(f"/api/tasks/{pid}/answer", {"approve": True, "choice": "maintenance"})
        v = self.wait_project(pid, "maintenance")
        self.assertTrue(any("Gave" in l["text"] for l in v["timeline"]))
        tid = self.call("/api/tasks", {"title": "Small fix later", "project_id": pid})["id"]
        self.assertEqual(self.call(f"/api/tasks/{tid}")["parent_id"], pid)
        self.call(f"/api/projects/{pid}/close", {})
        self.assertEqual(self.project(pid)["project"]["status"], "closed")

    def test_project_helpers_and_deny(self):
        pid = self.call("/api/tasks", {"title": "Plan the lab helpers-please", "kind": "project"})["id"]
        v = self.wait_project(pid, "needs_you", "approval")
        parts = [t for t in v["tasks"] if t["kind"] == "planpart"]
        self.assertEqual(len(parts), 1)
        self.assertEqual(parts[0]["status"], "done")
        self.call(f"/api/tasks/{pid}/answer", {"approve": False, "choice": "deny"})
        self.assertEqual(self.project(pid)["project"]["status"], "cancelled")

    def test_project_takeover_and_resume(self):
        self.call("/api/settings", {"phase_gate": True})
        pid = self.call("/api/tasks", {"title": "Tidy the cables", "kind": "project"})["id"]
        self.wait_project(pid, "needs_you", "approval")
        self.call(f"/api/tasks/{pid}/answer", {"approve": True})
        self.wait_project(pid, "needs_you", "gate")
        self.call(f"/api/projects/{pid}/takeover", {"reason": "I want to check something"})
        v = self.project(pid)
        self.assertEqual(v["project"]["status"], "paused")
        self.assertEqual(v["paused"]["reason"], "I want to check something")
        self.call(f"/api/projects/{pid}/resume", {})
        v = self.wait_project(pid, "needs_you", "gate")
        self.assertIn("Start it?", v["project"]["question"])
        # New directions while paused: the Lead revises the plan, finished steps keep their work
        self.call(f"/api/projects/{pid}/takeover", {"reason": "change"})
        self.call(f"/api/projects/{pid}/change", {"note": "Write it up twice"})
        v = self.wait_project(pid, "needs_you", "approval")
        self.assertEqual(v["plan"]["phases"][0]["steps"][0]["state"], "done")
        self.call(f"/api/tasks/{pid}/answer", {"approve": True})
        v = self.wait_project(pid, "needs_you", "wrapup")
        self.assertEqual(v["plan"]["phases"][1]["steps"][0]["title"], "Write it up again")

    def test_task_chat_and_change(self):
        rid = self.role("Researcher")["id"]
        tid = self.call("/api/tasks", {"title": "Summarise logs", "role_id": rid})["id"]
        self.wait(tid, "done")
        self.call(f"/api/tasks/{tid}/chat", {"text": "Which log was biggest?"})
        end = time.time() + 8
        while time.time() < end:
            t = self.call(f"/api/tasks/{tid}")
            if t["status"] == "done" and len(t["payload"].get("chat", [])) == 2:
                break
            time.sleep(0.1)
        self.assertEqual(t["payload"]["chat"][1]["text"], "Got your message. Here is my answer.")
        self.call(f"/api/tasks/{tid}/change", {"title": "Summarise last week's logs", "details": "Only errors"})
        t = self.wait(tid, "done")
        self.assertEqual(t["title"], "Summarise last week's logs")
        self.assertTrue(any("Changed the task" in l["text"] for l in t["log"]))

    def test_review_and_merge(self):
        dev = self.role("Developer")
        tid = self.call("/api/tasks", {"title": "make-file and needs-fix", "role_id": dev["id"]})["id"]
        t = self.wait(tid, "needs_you", secs=20)
        self.assertTrue(t["payload"].get("merge"))
        self.assertTrue(any(l["kind"] == "review" and "changes" in l["text"] for l in t["log"]))
        self.call(f"/api/tasks/{tid}/answer", {"approve": True})
        t = self.wait(tid, "done")
        ws = self.app.engine.workspace(dev)
        import subprocess
        files = subprocess.run(["git", "ls-tree", "--name-only", "main"], cwd=ws, capture_output=True, text=True).stdout
        self.assertIn("out-", files)

    def test_accounts(self):
        r = self.call("/api/setup/account", {"username": "malcolm", "password": "short"}, expect=400)
        self.call("/api/setup/account", {"username": "malcolm", "password": "long enough pw"})
        st = self.call("/api/state")["setup"]
        self.assertEqual(st["account"], "malcolm")
        from lighthouse.server import check_password
        acc = self.app.store.get("account")
        self.assertTrue(check_password(acc, "long enough pw"))
        self.assertFalse(check_password(acc, "wrong password"))
        void = r

    def test_signin_rules(self):
        from lighthouse.providers import _read_signin, clean_env
        ok = lambda cli, out: _read_signin(cli, out)["ok"]  # noqa: E731
        self.assertTrue(ok("claude", '{"loggedIn": true, "authMethod": "claude.ai", "apiProvider": "firstParty"}'))
        self.assertFalse(ok("claude", '{"loggedIn": true, "authMethod": "api_key", "apiProvider": "firstParty"}'))
        self.assertFalse(ok("claude", '{"loggedIn": true, "authMethod": "oauth", "apiProvider": "bedrock"}'))
        self.assertFalse(ok("claude", '{"loggedIn": false}'))
        self.assertTrue(ok("codex", "Logged in using ChatGPT"))
        self.assertFalse(ok("codex", "Logged in using an API key - sk-proj-***"))
        self.assertFalse(ok("codex", "Not logged in"))
        os.environ["OPENAI_API_KEY"] = "x"
        self.assertNotIn("OPENAI_API_KEY", clean_env())
        del os.environ["OPENAI_API_KEY"]

    def test_name_theme_rules(self):
        from lighthouse.names import normalise, theme_hint
        self.assertEqual(normalise([], []), (["jobs"], []))
        self.assertEqual(normalise(["jobs", "marvel"], []), (["marvel"], []))
        self.assertEqual(normalise(["jobs"], ["F1 drivers"]), ([], ["F1 drivers"]))
        self.assertIn("Star Wars", theme_hint(["starwars", "lotr"], ["F1 drivers"]))
        self.assertIn("F1 drivers", theme_hint(["starwars"], ["F1 drivers"]))
        # older single-theme settings still work
        self.app.store.set("name_theme", "norse")
        self.app.store._run("DELETE FROM settings WHERE key IN ('name_themes','name_customs')")
        self.assertEqual(self.app.engine.name_choice(), (["norse"], []))

    def test_access_levels(self):
        from lighthouse.engine import level, run_access
        r = self.role("Ops")
        self.assertEqual(r["access"], "inherit")
        self.assertEqual(level(r, "autonomous"), "autonomous")
        self.call("/api/settings", {"access_default": "strict"})
        self.assertEqual(self.call("/api/state")["setup"]["access_default"], "strict")
        self.assertEqual(run_access(level(r, "strict")), "readonly")
        self.call("/api/roles", {**r, "access": "autonomous"})
        self.assertEqual(level(self.role("Ops"), "strict"), "autonomous")
        self.assertEqual(level({"access": "safe"}), "cautious")
        self.call("/api/roles", {**r, "access": "everything"}, expect=400)

    def test_profile_and_skills(self):
        r = self.role("Ops")
        end = time.time() + 5
        while time.time() < end and not self.call(f"/api/roles/{r['id']}")["profile"]:
            self.app.engine.fill_profiles()
        self.assertIn("## Who", self.call(f"/api/roles/{r['id']}")["profile"])
        self.call(f"/api/roles/{r['id']}/profile", {"extra": "Never touch the NAS."})
        self.assertIn("Never touch the NAS.", self.app.engine.prompt(self.app.store.role(r["id"]), {"id": 1, "title": "x", "details": "", "answer": "", "question": ""}))
        self.call(f"/api/roles/{r['id']}/skill", {"name": "Restart Docker App", "content": "Use when an app hangs.\n1. Restart it."})
        skills = self.call(f"/api/roles/{r['id']}")["skill_list"]
        self.assertEqual(skills[0]["name"], "restart-docker-app.md")
        self.call(f"/api/roles/{r['id']}/skill", {"name": "restart-app", "content": "Use when.", "old": "restart-docker-app.md"})
        self.assertEqual([k["name"] for k in self.call(f"/api/roles/{r['id']}")["skill_list"]], ["restart-app.md"])
        self.call(f"/api/roles/{r['id']}/skill-delete", {"name": "restart-app.md"})
        self.assertEqual(self.call(f"/api/roles/{r['id']}")["skill_list"], [])
        names = self.call("/api/suggest-name", {"title": "Researcher", "job": "Finds"})["names"]
        self.assertGreaterEqual(len(names), 1)

    def test_usage_readers(self):
        from lighthouse import providers as pr
        pr.USAGE.clear()
        pr.read_claude_usage({"type": "rate_limit_event", "rate_limit_info": {"rateLimitType": "seven_day", "utilization": 0.55,
                              "unifiedWindows": {"five_hour": {"utilization": 0.14, "resetsAt": 100},
                                                 "seven_day": {"utilization": 0.55, "resetsAt": 200}}}})
        self.assertEqual((pr.USAGE["claude"]["session"]["pct"], pr.USAGE["claude"]["week"]["pct"]), (14.0, 55.0))
        pr.read_codex_usage({"primary": {"used_percent": 12.5, "window_minutes": 300, "resets_at": 5},
                             "secondary": {"used_percent": 40.0, "window_minutes": 10080}})
        self.assertEqual((pr.USAGE["codex"]["session"]["pct"], pr.USAGE["codex"]["week"]["pct"]), (12.5, 40.0))
        self.assertEqual(pr._codex_limits({"payload": {"type": "token_count", "rate_limits": {"primary": {}}}}), {"primary": {}})

    def test_models(self):
        from lighthouse.engine import guess_difficulty
        self.assertEqual(guess_difficulty({"title": "Debug the backup script", "details": ""}), "hard")
        self.assertEqual(guess_difficulty({"title": "Summarise the logs", "details": ""}), "simple")
        r = self.role("Developer")
        self.assertEqual((r["provider"], r["model"], r["backup_model"]), ("claude", "opus", "high"))
        self.call(f"/api/roles/{r['id']}/models", {"provider": "codex", "model": "auto", "backup_model": "opus"})
        r = self.role("Developer")
        self.assertEqual((r["provider"], r["model"], r["backup_model"]), ("codex", "auto", "opus"))
        t = {"id": 0, "title": "Summarise the logs", "details": "", "payload": {"difficulty": "simple"}}
        self.assertEqual(self.app.engine.model_for(r, t, "codex"), "low")
        self.assertEqual(self.app.engine.model_for(r, t, "claude"), "opus")

    def test_auto_ai(self):
        from lighthouse import providers as pr
        e = self.app.engine
        r = self.role("Ops")
        self.call(f"/api/roles/{r['id']}/models", {"provider": "auto", "model": "fast"})
        r = self.role("Ops")
        pr.USAGE.clear()
        pr.note_usage("claude", {"pct": 90, "resets": None}, {"pct": 50, "resets": None})
        pr.note_usage("codex", {"pct": 10, "resets": None}, {"pct": 20, "resets": None})
        self.assertEqual(e.pick_provider(r)[0], "codex")
        self.assertEqual(e.model_for(r, {"id": 0, "payload": {}}, "claude"), "haiku")
        pr.note_usage("codex", {"pct": 99, "resets": None})
        self.assertTrue(e.quota_full("codex"))
        self.assertEqual(e.pick_provider(r)[0], "claude")
        pr.USAGE.clear()

    def test_runaway_guard(self):
        e = self.app.engine
        lead = self.role("Lead")
        parent = None
        for i in range(e.MAX_CHAIN):
            parent = self.app.store.add_task(f"step {i}", "", lead["id"], parent_id=parent, status="done")
        self.assertIn("in a row", e.runaway(parent))
        pid = self.app.store.add_task("Big project", "", lead["id"], kind="project", status="active")
        for i in range(e.MAX_PROJECT_TASKS):
            self.app.store.add_task(f"t{i}", "", lead["id"], parent_id=pid, status="done")
        self.assertIn("already has", e.runaway(pid))

    def test_update_waits_for_running_tasks(self):
        from lighthouse.updater import Updater, backup_db
        e = self.app.engine
        up = Updater()
        up.can_update = lambda: True
        installed = []
        up._install = lambda engine, store: installed.append(1)
        e.busy[999] = 1
        up.apply(e, self.app.store)
        self.assertEqual((up.info["status"], e.paused, installed), ("waiting", "update", []))
        e.busy.pop(999)
        time.sleep(2.5)
        self.assertEqual(installed, [1])
        self.assertTrue(os.path.exists(backup_db(self.app.store)))
        e.paused = ""

    def test_pictures(self):
        from lighthouse import avatars
        r = self.role("Ops")
        req = urllib.request.Request(self.base + f"/avatars/{r['id']}")
        with urllib.request.urlopen(req) as resp:
            self.assertEqual(resp.headers["Content-Type"].split(";")[0], "image/svg+xml")
            self.assertIn(b"<svg", resp.read())
        png = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
        self.call(f"/api/roles/{r['id']}/picture", {"action": "upload", "data": png})
        self.assertEqual(self.role("Ops")["avatar"], "upload")
        with urllib.request.urlopen(self.base + f"/avatars/{r['id']}") as resp:
            self.assertEqual(resp.headers["Content-Type"].split(";")[0], "image/png")
        self.call(f"/api/roles/{r['id']}/picture", {"action": "initials"})
        self.assertIsNone(avatars.find_file(self.home, r["id"]))
        self.call(f"/api/roles/{r['id']}/picture", {"action": "upload", "data": "data:text/html;base64,PGI+"}, expect=400)
        self.assertIn(b"SU", avatars.initials_svg("Spider Man").replace(b"SM", b"SU"))

    def test_picture_lookup_rules(self):
        import json as j
        from lighthouse import avatars
        calls = []

        def fake_get(url, timeout=15):
            calls.append(url)
            if "wikidata" in url:
                qid = url.rsplit("/", 1)[1].split(".")[0]
                human = {"entities": {qid: {"claims": {"P31": [{"mainsnak": {"datavalue": {"value": {"id": "Q5" if qid == "Q1" else "Q15632617"}}}}]}}}}
                return j.dumps(human).encode(), "application/json"
            if "upload.wikimedia" in url:
                return b"\xff\xd8jpeg", "image/jpeg"
            person = "Hamilton" in url
            page = {"title": "Lewis Hamilton" if person else "Superman", "pageprops": {"wikibase_item": "Q1" if person else "Q79015"},
                    "thumbnail": {"source": "https://upload.wikimedia.org/x.jpg"}}
            return j.dumps({"query": {"pages": [page]}}).encode(), "application/json"
        old = avatars._get
        avatars._get = fake_get
        try:
            self.assertEqual(avatars.look_up("Superman", ["DC Comics"])[1:], ("jpg", "Superman"))
            self.assertIsNone(avatars.look_up("Lewis Hamilton", ["F1 drivers"]))   # real people get initials
        finally:
            avatars._get = old

    def test_daily_meeting(self):
        e = self.app.engine
        self.assertIsNone(e.hold_meeting())                       # nothing happened yet: no meeting
        tid = self.call("/api/tasks", {"title": "Summarise the logs", "role_id": self.role("Researcher")["id"]})["id"]
        self.wait(tid, "done")
        b = e.hold_meeting()
        self.assertIn("## What the team did", b["text"])
        self.assertIn("Summarise the logs", b["text"])
        st = self.call("/api/state")["setup"]
        self.assertEqual(st["briefing"]["text"], b["text"])
        r = self.app.store.role(self.role("Ops")["id"])
        self.assertIn("Latest team briefing", e.prompt(r, {"id": 9, "title": "x", "details": "", "answer": "", "question": ""}))
        self.assertIsNone(e.hold_meeting())                       # no news since: skipped
        self.assertTrue(e.hold_meeting(force=True))
        self.call("/api/settings", {"meeting_time": "25:00"}, expect=400)
        self.call("/api/settings", {"meeting_on": False, "meeting_time": "07:15"})
        self.assertEqual((self.call("/api/state")["setup"]["meeting_on"], self.call("/api/state")["setup"]["meeting_time"]), (False, "07:15"))

    def test_switch_back_at_real_reset(self):
        from lighthouse import providers as pr
        pr.USAGE.clear()
        soon = time.time() + 1200
        pr.note_usage("claude", {"pct": 100, "resets": soon}, {"pct": 40, "resets": time.time() + 86400 * 3})
        self.assertAlmostEqual(self.app.engine.reset_time("claude"), soon, delta=1)
        pr.USAGE.clear()
        self.assertGreater(self.app.engine.reset_time("claude"), time.time() + 3 * 3600 - 5)

    def test_dungeon_keeper(self):
        ops = self.role("Ops")
        sid = self.call("/api/vault/secret", {"name": "NAS admin", "username": "root", "value": "hunter2-long-pw",
                                              "hosts": "nas.local, 192.168.1.10", "totp": "JBSWY3DPEHPK3PXP"})["id"]
        v = self.call("/api/vault")
        self.assertNotIn("hunter2", json.dumps(v))                         # values never leave unless you ask
        # an agent asks for a secret it may not use yet: you're asked
        tid = self.call("/api/tasks", {"title": "need-secret for backups", "role_id": ops["id"]})["id"]
        t = self.wait(tid, "needs_you")
        self.assertEqual(t["payload"]["keeper"]["sid"], sid)
        self.call(f"/api/tasks/{tid}/answer", {"choice": "always", "approve": True})
        self.wait(tid, "done")
        self.assertEqual(self.call("/api/vault")["secrets"][0]["grants"][str(ops["id"])], "always")
        # the Keeper runs the command with the value filled in; the agent only sees blanked-out output
        tid2 = self.call("/api/tasks", {"title": "leak-secret please", "role_id": ops["id"]})["id"]
        t2 = self.wait(tid2, "done")
        self.assertNotIn("hunter2", t2["output"])
        self.assertNotIn("aHVudGVyMi1sb25nLXB3", t2["output"])      # not even base64-encoded
        self.assertIn("user=root at nas.local: [secret: NAS admin]", t2["output"])
        self.assertIn("env:nothing", t2["output"])                  # no raw value in the agent's environment
        # what the Keeper refuses: printing it, the wrong host, a look-alike host; two-factor codes work
        tid3 = self.call("/api/tasks", {"title": "keeper-tricks please", "role_id": ops["id"]})["id"]
        out = self.wait(tid3, "done")["output"]
        self.assertIn("won't run echo", out)
        self.assertEqual(out.count("may only be used with: nas.local, 192.168.1.10"), 2)
        self.assertRegex(out, r"\n\d{6}\n")
        # tickets stop working when the run ends
        self.assertEqual(self.app.engine.keeper.handle("made-up", {"action": "list"})[0], 403)
        self.assertFalse(any("hunter2" in l["text"] for l in t2["log"]))
        with open(os.path.join(self.app.engine.workspace(ops), "notes", "leak.md")) as f:
            self.assertNotIn("hunter2", f.read())
        self.assertEqual(self.call("/api/vault/reveal", {"id": sid})["value"], "hunter2-long-pw")
        actions = [l["action"] for l in self.call("/api/vault")["log"]]
        self.assertIn("used (sh)", actions)
        self.assertIn("allowed always", actions)
        # supervised agents are always asked
        self.call("/api/settings", {"access_default": "strict"})
        self.assertEqual(self.app.engine.secrets_for(self.app.store.role(ops["id"]), {"payload": {}}), [])

    def test_vault_types_totp_and_expiry(self):
        from lighthouse.vault import totp, scrub
        self.assertEqual(totp("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", at=59, digits=8), "94287082")   # RFC 6238 test vector
        self.call("/api/vault/secret", {"name": "GitHub", "type": "totp", "value": "otpauth://totp/x?secret=JBSWY3DPEHPK3PXP"})
        self.call("/api/vault/secret", {"name": "Bad seed", "type": "totp", "value": "not a seed!"}, expect=400)
        self.call("/api/vault/secret", {"name": "Key", "type": "ssh_key", "value": "just text"}, expect=400)
        soon = time.strftime("%Y-%m-%d", time.localtime(time.time() + 5 * 86400))
        self.call("/api/vault/secret", {"name": "HA token", "type": "token", "value": "abcdefgh12345", "expires": soon})
        self.assertEqual(self.call("/api/state")["setup"]["vault_expiring"], [["HA token", 5]])
        got = {x["name"]: x for x in self.call("/api/vault")["secrets"]}
        self.assertEqual(got["GitHub"]["type"], "totp")
        self.assertNotIn("JBSWY3DPEHPK3PXP", json.dumps(got))
        self.assertEqual(scrub("x 68756e746572322d6c6f6e672d7077 y", [("N", "hunter2-long-pw")]), "x [secret: N] y")

    def test_local_requests_need_sign_in(self):
        self.call("/api/setup/account", {"username": "malcolm", "password": "a good password"})
        self.call("/api/vault", headers={"Authorization": ""}, expect=403)
        self.call("/api/vault/reveal", {"id": "x"}, headers={"Authorization": ""}, expect=403)

    def test_vault_passphrase(self):
        self.call("/api/vault/secret", {"name": "Router", "value": "abcd-1234"})
        self.call("/api/vault/passphrase", {"passphrase": "short"}, expect=400)
        self.call("/api/vault/passphrase", {"passphrase": "a long passphrase"})
        self.call("/api/vault/lock", {})
        self.assertTrue(self.call("/api/vault")["locked"])
        self.call("/api/vault/unlock", {"passphrase": "wrong passphrase!"}, expect=400)
        self.call("/api/vault/unlock", {"passphrase": "a long passphrase"})
        self.assertEqual(self.call("/api/vault")["secrets"][0]["name"], "Router")

    def test_picture_from_link(self):
        from lighthouse import avatars
        r = self.role("Ops")
        old = avatars._get
        avatars._get = lambda url, timeout=15: (b"\x89PNGfake", "image/png") if url.endswith(".png") else (b"<svg/>", "image/svg+xml")
        try:
            self.call(f"/api/roles/{r['id']}/picture", {"action": "url", "url": "https://example.com/a.png"})
            self.assertEqual(self.role("Ops")["avatar"], "link")
            self.call(f"/api/roles/{r['id']}/picture", {"action": "url", "url": "https://example.com/a.svg"}, expect=400)
            self.call(f"/api/roles/{r['id']}/picture", {"action": "url", "url": "file:///etc/passwd"}, expect=400)
        finally:
            avatars._get = old

    def test_parse_blocks(self):
        text = 'Hi\n```lighthouse-task\n{"role":"Ops","title":"t"}\n```\n```lighthouse-status\n{"state":"done"}\n```'
        clean, handoffs, status = parse_blocks(text)
        self.assertEqual((clean, handoffs[0]["role"], status["state"]), ("Hi", "Ops", "done"))
        self.assertEqual(parse_blocks("no blocks"), ("no blocks", [], None))


if __name__ == "__main__":
    unittest.main()
