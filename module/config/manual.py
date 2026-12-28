"""One-shot frontend requests, shared by the server and scheduler process."""
from contextlib import contextmanager
from pathlib import Path
import sqlite3
import uuid

MANUAL = '手动执行'
# Server-side copies of live child-process suspension snapshots, never config.
active_task_suspensions = {}


class ManualStore:
    def __init__(self, name, path=None):
        self.name = name
        self.path = Path(path or Path(__file__).resolve().parents[2] / 'config/activity/manual.sqlite3')

    @contextmanager
    def connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=10)
        try:
            db.execute('CREATE TABLE IF NOT EXISTS requests '
                       '(name TEXT, task TEXT, token TEXT, run_at TEXT, PRIMARY KEY(name, task))')
            if not self._has_run_at(db):
                with db:
                    db.execute('BEGIN IMMEDIATE')
                    if not self._has_run_at(db):
                        db.execute('ALTER TABLE requests ADD COLUMN run_at TEXT')
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _has_run_at(db):
        return any(column[1] == 'run_at' for column in db.execute('PRAGMA table_info(requests)'))

    def snapshot(self):
        if not self.path.exists():
            return {}
        with self.connect() as db:
            return {task: (token, run_at) for task, token, run_at in db.execute(
                'SELECT task, token, run_at FROM requests WHERE name=? ORDER BY rowid', (self.name,))}

    def pending(self):
        return {task: token for task, (token, run_at) in self.snapshot().items() if run_at is None}

    def request(self, task, *, run_at=None):
        with self.connect() as db:
            # Repeated clicks while queued coalesce. A click during execution
            # can replace a delayed retry and is never postponed by it.
            timestamp = run_at.isoformat() if run_at is not None else None
            db.execute('INSERT INTO requests (name, task, token, run_at) VALUES (?, ?, ?, ?) '
                       'ON CONFLICT(name, task) DO UPDATE SET token=excluded.token, run_at=NULL '
                       'WHERE requests.run_at IS NOT NULL AND excluded.run_at IS NULL',
                       (self.name, task, uuid.uuid4().hex, timestamp))

    def consume(self, task, token):
        with self.connect() as db:
            return db.execute('DELETE FROM requests WHERE name=? AND task=? AND token=?',
                              (self.name, task, token)).rowcount == 1

    def clear(self, task=None):
        if not self.path.exists():
            return
        with self.connect() as db:
            if task is None:
                db.execute('DELETE FROM requests WHERE name=?', (self.name,))
            else:
                db.execute('DELETE FROM requests WHERE name=? AND task=?', (self.name, task))


class CooperationStore(ManualStore):
    """Accepted friend invitations; only the main executor may start these runs."""

    def __init__(self, name, path=None):
        super().__init__(name, path or Path(__file__).resolve().parents[2] /
                         'config/activity/cooperation.sqlite3')
