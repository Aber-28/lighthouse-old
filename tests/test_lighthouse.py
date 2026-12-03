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
        self.app.engine.start()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.app))
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.app.engine.running = False
        self.httpd.shutdown()
        shutil.rmtree(self.home, ignore_errors=True)

    def call(self, path, body=None, headers=None):
        h = {"Content-Type": "application/json", "X-Lighthouse": "1", **(headers or {})}
        req = urllib.request.Request(self.base + path, data=None if body is None else json.dumps(body).encode(),
                                     headers=h)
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
        self.wait(tid, "done")
        child = next(t for t in self.call("/api/state")["tasks"] if t["parent_id"] == tid)
        self.assertEqual(child["role_id"], self.role("Developer")["id"])
        self.wait(child["id"], "done")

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
        tid = self.call("/api/tasks", {"title": "fail-me", "role_id": self.role("Developer")["id"]})["id"]
        t = self.wait(tid, "failed")
        self.assertIn("Pretend failure", t["output"])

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
            self.call("/api/roles", {"name": "X", "provider": "gpt"})
        self.assertEqual(e.exception.code, 400)
        rid = self.call("/api/roles", {"name": "Writer", "job": "Writes", "provider": "codex"})["id"]
        self.assertEqual(self.role("Writer")["id"], rid)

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

    def test_parse_blocks(self):
        text = 'Hi\n```lighthouse-task\n{"role":"Ops","title":"t"}\n```\n```lighthouse-status\n{"state":"done"}\n```'
        clean, handoffs, status = parse_blocks(text)
        self.assertEqual((clean, handoffs[0]["role"], status["state"]), ("Hi", "Ops", "done"))
        self.assertEqual(parse_blocks("no blocks"), ("no blocks", [], None))


if __name__ == "__main__":
    unittest.main()
