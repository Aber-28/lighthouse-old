"""SQLite storage for roles, tasks and the activity log. One file, one lock."""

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
"""

DEFAULT_ROLES = [
    ("Researcher", "Finds, checks and summarises information", "claude"),
    ("Developer", "Writes, fixes and tests code and scripts", "codex"),
    ("Ops", "Looks after servers and services on the homelab", "claude"),
]

TASK_FIELDS = ("title", "details", "role_id", "status", "question", "answer", "output",
               "session", "cost", "tokens", "allow_over", "parent_id")
ROLE_FIELDS = ("name", "job", "provider", "model", "access", "budget")


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            self.db.executescript(SCHEMA)
            if not self.db.execute("SELECT 1 FROM roles LIMIT 1").fetchone():
                for name, job, provider in DEFAULT_ROLES:
                    self.db.execute("INSERT INTO roles(name, job, provider, created) VALUES (?,?,?,?)",
                                    (name, job, provider, time.time()))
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

    # Roles
    def roles(self):
        return self._all("SELECT * FROM roles ORDER BY id")

    def role(self, role_id):
        return self._one("SELECT * FROM roles WHERE id=?", (role_id,))

    def role_by_name(self, name):
        return self._one("SELECT * FROM roles WHERE name=? COLLATE NOCASE", (name.strip(),))

    def save_role(self, data, role_id=None):
        vals = {k: data[k] for k in ROLE_FIELDS if k in data}
        if role_id:
            if vals:
                sets = ", ".join(f"{k}=?" for k in vals)
                self._run(f"UPDATE roles SET {sets} WHERE id=?", (*vals.values(), role_id))
            return role_id
        cols = ", ".join(vals) + ", created"
        marks = ", ".join("?" for _ in vals) + ", ?"
        return self._run(f"INSERT INTO roles({cols}) VALUES ({marks})", (*vals.values(), time.time()))

    def delete_role(self, role_id):
        self._run("UPDATE tasks SET role_id=NULL WHERE role_id=? AND status IN ('done','failed')", (role_id,))
        self._run("UPDATE tasks SET status='failed', output='Role was removed.' "
                  "WHERE role_id=? AND status IN ('queued','needs_you')", (role_id,))
        self._run("DELETE FROM roles WHERE id=?", (role_id,))

    def spent_this_month(self, role_id):
        t = time.localtime()
        start = time.mktime((t.tm_year, t.tm_mon, 1, 0, 0, 0, 0, 0, -1))
        row = self._one("SELECT COALESCE(SUM(cost),0) AS s FROM tasks WHERE role_id=? AND updated>=?",
                        (role_id, start))
        return row["s"]

    # Tasks
    def tasks(self, limit=300):
        return self._all("SELECT id, title, details, role_id, status, question, cost, tokens, parent_id, "
                         "created, updated FROM tasks ORDER BY id DESC LIMIT ?", (limit,))

    def task(self, task_id):
        return self._one("SELECT * FROM tasks WHERE id=?", (task_id,))

    def add_task(self, title, details="", role_id=None, parent_id=None):
        now = time.time()
        return self._run("INSERT INTO tasks(title, details, role_id, parent_id, created, updated) "
                         "VALUES (?,?,?,?,?,?)", (title.strip(), details.strip(), role_id, parent_id, now, now))

    def update_task(self, task_id, **fields):
        vals = {k: v for k, v in fields.items() if k in TASK_FIELDS}
        sets = ", ".join(f"{k}=?" for k in vals) + ", updated=?"
        self._run(f"UPDATE tasks SET {sets} WHERE id=?", (*vals.values(), time.time(), task_id))

    def next_queued(self, role_id):
        return self._one("SELECT * FROM tasks WHERE role_id=? AND status='queued' ORDER BY id LIMIT 1", (role_id,))

    def reset_running(self):
        """After a restart nothing is really running, so put those tasks back in the queue."""
        self._run("UPDATE tasks SET status='queued' WHERE status='running'")

    # Log
    def log(self, task_id, kind, text):
        self._run("INSERT INTO log(task_id, ts, kind, text) VALUES (?,?,?,?)",
                  (task_id, time.time(), kind, str(text)[:4000]))

    def task_log(self, task_id):
        return self._all("SELECT ts, kind, text FROM log WHERE task_id=? ORDER BY id", (task_id,))

    def recent_log(self, kind, limit=20):
        return self._all("SELECT task_id, ts, text FROM log WHERE kind=? ORDER BY id DESC LIMIT ?", (kind, limit))
