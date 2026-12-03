"""SQLite storage: roles, tasks, activity log, settings and sign-in sessions. One file, one lock."""

import json
import sqlite3
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS roles (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE COLLATE NOCASE,
  job TEXT NOT NULL DEFAULT '',
  provider TEXT NOT NULL DEFAULT 'claude',
  model TEXT NOT NULL DEFAULT '',
  access TEXT NOT NULL DEFAULT 'safe',
  budget REAL NOT NULL DEFAULT 0,
  created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS tasks (
  id INTEGER PRIMARY KEY,
  title TEXT NOT NULL,
  details TEXT NOT NULL DEFAULT '',
  role_id INTEGER REFERENCES roles(id),
  status TEXT NOT NULL DEFAULT 'queued',
  question TEXT NOT NULL DEFAULT '',
  answer TEXT NOT NULL DEFAULT '',
  output TEXT NOT NULL DEFAULT '',
  session TEXT NOT NULL DEFAULT '',
  cost REAL NOT NULL DEFAULT 0,
  tokens INTEGER NOT NULL DEFAULT 0,
  allow_over INTEGER NOT NULL DEFAULT 0,
  parent_id INTEGER,
  created REAL NOT NULL,
  updated REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS log (
  id INTEGER PRIMARY KEY,
  task_id INTEGER NOT NULL,
  ts REAL NOT NULL,
  kind TEXT NOT NULL,
  text TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS log_task ON log(task_id);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, created REAL NOT NULL, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS vault_log (id INTEGER PRIMARY KEY, ts REAL NOT NULL, secret TEXT NOT NULL,
                                      agent TEXT NOT NULL, task_id INTEGER, action TEXT NOT NULL);
"""

# Columns added after 0.1.0. Older databases get them on start.
MIGRATIONS = [
    ("roles", "title", "TEXT NOT NULL DEFAULT ''"),        # the job title (Researcher); `name` is the agent's own name
    ("roles", "is_lead", "INTEGER NOT NULL DEFAULT 0"),
    ("roles", "review", "INTEGER NOT NULL DEFAULT 0"),      # have a teammate review this role's finished work
    ("tasks", "kind", "TEXT NOT NULL DEFAULT 'work'"),      # work | hire | review | merge
    ("tasks", "payload", "TEXT NOT NULL DEFAULT '{}'"),
    ("tasks", "branch", "TEXT NOT NULL DEFAULT ''"),
    ("tasks", "rounds", "INTEGER NOT NULL DEFAULT 0"),      # review rounds so far
    ("tasks", "provider_used", "TEXT NOT NULL DEFAULT ''"),
    ("roles", "profile", "TEXT NOT NULL DEFAULT ''"),       # written by the AI: who this agent is
    ("roles", "extra", "TEXT NOT NULL DEFAULT ''"),         # your own additions, always followed
    ("roles", "backup_model", "TEXT NOT NULL DEFAULT ''"),  # model on the other AI, used when it takes over
    ("roles", "avatar", "TEXT NOT NULL DEFAULT ''"),        # where the picture came from: a page title, "upload", or ""
    ("roles", "avatar_v", "REAL NOT NULL DEFAULT 0"),        # changes when the picture changes (so browsers reload it)
]

DEFAULT_ROLES = [
    # title, job, provider, is_lead, review, model, backup model (on the other AI)
    ("Lead", "Turns your goals into a plan, hands tasks to the team and hires new roles when needed", "claude", 1, 0, "sonnet", "medium"),
    ("Researcher", "Finds, checks and summarises information", "claude", 0, 0, "haiku", "low"),
    ("Developer", "Writes, fixes and tests code and scripts", "claude", 0, 1, "opus", "high"),
    ("Ops", "Looks after servers and services on the homelab", "claude", 0, 0, "auto", "auto"),
]

TASK_FIELDS = ("title", "details", "role_id", "status", "question", "answer", "output", "session", "cost",
               "tokens", "allow_over", "parent_id", "kind", "payload", "branch", "rounds", "provider_used")
ROLE_FIELDS = ("name", "title", "job", "provider", "model", "backup_model", "access", "budget", "is_lead", "review",
               "profile", "extra", "avatar", "avatar_v")


class Store:
    def __init__(self, path):
        self.path = path
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            self.db.executescript(SCHEMA)
            for table, col, decl in MIGRATIONS:
                cols = {r["name"] for r in self.db.execute(f"PRAGMA table_info({table})")}
                if col not in cols:
                    self.db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
            self.db.execute("UPDATE roles SET title=name WHERE title=''")
            self.db.execute("UPDATE roles SET access='cautious' WHERE access='safe'")
            self.db.execute("UPDATE roles SET access='autonomous' WHERE access='full'")
            if not self.db.execute("SELECT 1 FROM roles LIMIT 1").fetchone():
                for title, job, provider, lead, review, model, backup in DEFAULT_ROLES:
                    self.db.execute("INSERT INTO roles(name, title, job, provider, is_lead, review, model, backup_model, "
                                    "access, created) VALUES (?,?,?,?,?,?,?,?,'inherit',?)",
                                    (title, title, job, provider, lead, review, model, backup, time.time()))
            self.db.commit()

    def _all(self, sql, args=()):
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def _one(self, sql, args=()):
        rows = self._all(sql, args)
        return rows[0] if rows else None

    def _run(self, sql, args=()):
        with self.lock:
            cur = self.db.execute(sql, args)
            self.db.commit()
            return cur.lastrowid

    # Settings
    def get(self, key, default=None):
        row = self._one("SELECT value FROM settings WHERE key=?", (key,))
        return json.loads(row["value"]) if row else default

    def set(self, key, value):
        self._run("INSERT INTO settings(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                  (key, json.dumps(value)))

    # Sessions (signed-in browsers)
    def add_session(self, sid, days=30):
        now = time.time()
        self._run("DELETE FROM sessions WHERE expires<?", (now,))
        self._run("INSERT INTO sessions(id, created, expires) VALUES (?,?,?)", (sid, now, now + days * 86400))

    def session_ok(self, sid):
        return bool(sid) and bool(self._one("SELECT 1 FROM sessions WHERE id=? AND expires>?", (sid, time.time())))

    def drop_session(self, sid=None):
        if sid:
            self._run("DELETE FROM sessions WHERE id=?", (sid,))
        else:
            self._run("DELETE FROM sessions")

    # Roles
    def roles(self):
        return self._all("SELECT * FROM roles ORDER BY is_lead DESC, id")

    def role(self, role_id):
        return self._one("SELECT * FROM roles WHERE id=?", (role_id,))

    def lead(self):
        return self._one("SELECT * FROM roles WHERE is_lead=1 ORDER BY id LIMIT 1")

    def role_by_name(self, name):
        """Finds a role by its agent name or its job title."""
        name = str(name or "").strip()
        return (self._one("SELECT * FROM roles WHERE name=? COLLATE NOCASE", (name,))
                or self._one("SELECT * FROM roles WHERE title=? COLLATE NOCASE ORDER BY id LIMIT 1", (name,)))

    def save_role(self, data, role_id=None):
        vals = {k: data[k] for k in ROLE_FIELDS if k in data}
        if role_id:
            if vals:
                sets = ", ".join(f"{k}=?" for k in vals)
                self._run(f"UPDATE roles SET {sets} WHERE id=?", (*vals.values(), role_id))
            return role_id
        vals.setdefault("title", vals.get("name", ""))
        cols = ", ".join(vals) + ", created"
        marks = ", ".join("?" for _ in vals) + ", ?"
        return self._run(f"INSERT INTO roles({cols}) VALUES ({marks})", (*vals.values(), time.time()))

    def delete_role(self, role_id):
        self._run("UPDATE tasks SET role_id=NULL WHERE role_id=? AND status IN "
                  "('done','failed','closed','cancelled','maintenance')", (role_id,))
        self._run("UPDATE tasks SET status='failed', output='Role was removed.' "
                  "WHERE role_id=? AND status IN ('queued','needs_you','waiting','held')", (role_id,))
        self._run("DELETE FROM roles WHERE id=?", (role_id,))

    def spent_this_month(self, role_id):
        t = time.localtime()
        start = time.mktime((t.tm_year, t.tm_mon, 1, 0, 0, 0, 0, 0, -1))
        row = self._one("SELECT COALESCE(SUM(cost),0) AS s FROM tasks WHERE role_id=? AND updated>=?",
                        (role_id, start))
        return row["s"]

    # Tasks
    def tasks(self, limit=300):
        rows = self._all("SELECT id, title, details, role_id, status, question, cost, tokens, parent_id, kind, "
                         "payload, branch, rounds, provider_used, created, updated FROM tasks ORDER BY id DESC LIMIT ?",
                         (limit,))
        for r in rows:
            r["payload"] = json.loads(r["payload"] or "{}")
        return rows

    def task(self, task_id):
        t = self._one("SELECT * FROM tasks WHERE id=?", (task_id,))
        if t:
            t["payload"] = json.loads(t["payload"] or "{}")
        return t

    def add_task(self, title, details="", role_id=None, parent_id=None, kind="work", payload=None,
                 status="queued", question=""):
        now = time.time()
        return self._run("INSERT INTO tasks(title, details, role_id, parent_id, kind, payload, status, question, "
                         "created, updated) VALUES (?,?,?,?,?,?,?,?,?,?)",
                         (title.strip(), details.strip(), role_id, parent_id, kind, json.dumps(payload or {}),
                          status, question, now, now))

    def update_task(self, task_id, **fields):
        vals = {k: (json.dumps(v) if k == "payload" else v) for k, v in fields.items() if k in TASK_FIELDS}
        sets = ", ".join(f"{k}=?" for k in vals) + ", updated=?"
        self._run(f"UPDATE tasks SET {sets} WHERE id=?", (*vals.values(), time.time(), task_id))

    def descendants(self, task_id):
        return self._all("WITH RECURSIVE d(id) AS (SELECT id FROM tasks WHERE parent_id=? "
                         "UNION SELECT t.id FROM tasks t JOIN d ON t.parent_id=d.id) "
                         "SELECT id, status, kind FROM tasks WHERE id IN (SELECT id FROM d)", (task_id,))

    def active_projects(self):
        return self._all("SELECT id FROM tasks WHERE kind='project' AND status='active'")

    def projects(self, statuses):
        marks = ",".join("?" * len(statuses))
        return self._all(f"SELECT id FROM tasks WHERE kind='project' AND status IN ({marks}) ORDER BY id", tuple(statuses))

    def children(self, task_id, kind=None):
        rows = self._all("SELECT id FROM tasks WHERE parent_id=?" + (" AND kind=?" if kind else "") + " ORDER BY id",
                         (task_id, kind) if kind else (task_id,))
        return [self.task(r["id"]) for r in rows]

    def logs_for(self, task_ids, limit=400):
        if not task_ids:
            return []
        marks = ",".join("?" * len(task_ids))
        rows = self._all(f"SELECT task_id, ts, kind, text FROM log WHERE task_id IN ({marks}) ORDER BY id DESC LIMIT ?",
                         (*task_ids, limit))
        return rows[::-1]

    def tasks_with_status(self, status):
        return self._all("SELECT id FROM tasks WHERE status=? ORDER BY id", (status,))

    def next_queued(self, role_id):
        return self.task((self._one("SELECT id FROM tasks WHERE role_id=? AND status='queued' ORDER BY id LIMIT 1",
                                    (role_id,)) or {}).get("id", -1))

    def reset_running(self):
        """After a restart nothing is really running, so put those tasks back in the queue."""
        self._run("UPDATE tasks SET status='queued' WHERE status='running' AND kind IN ('work','review','project','planpart')")
        self._run("UPDATE tasks SET status='needs_you' WHERE status='running' AND kind='hire'")

    # Log
    def log(self, task_id, kind, text):
        self._run("INSERT INTO log(task_id, ts, kind, text) VALUES (?,?,?,?)",
                  (task_id, time.time(), kind, str(text)[:4000]))

    def vault_log(self, secret, agent, task_id, action):
        self._run("INSERT INTO vault_log(ts, secret, agent, task_id, action) VALUES (?,?,?,?,?)",
                  (time.time(), secret, agent, task_id, action))

    def vault_history(self, limit=100):
        return self._all("SELECT * FROM vault_log ORDER BY id DESC LIMIT ?", (limit,))

    def scrub_log(self, task_id, pairs):
        """Blanks secret values out of a task's activity log."""
        from .vault import scrub
        with self.lock:
            rows = self.db.execute("SELECT id, text FROM log WHERE task_id=?", (task_id,)).fetchall()
            for r in rows:
                new = scrub(r["text"], pairs)
                if new != r["text"]:
                    self.db.execute("UPDATE log SET text=? WHERE id=?", (new, r["id"]))
            self.db.commit()

    def task_log(self, task_id):
        return self._all("SELECT ts, kind, text FROM log WHERE task_id=? ORDER BY id", (task_id,))
