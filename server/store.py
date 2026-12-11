"""SQLite ownership, sessions, and durable OCR work leases."""

import hashlib
import os
import shutil
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

RETENTION = 7 * 24 * 60 * 60
LEASE = 100
ATTEMPTS = 2


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class Store:
    def __init__(self, root: Path):
        self.root = root
        self.files = root / "jobs"
        self.database = root / "prismocr.sqlite3"
        self.ledger = Path(os.environ.get("PRISMOCR_DELETION_LEDGER", str(root / "deletions")))

    @contextmanager
    def connection(self):
        with contextmanager_connection(self.database) as db:
            yield db

    def initialize(self):
        if (self.root / ".restore-pending").exists():
            raise RuntimeError("An interrupted restore requires operator recovery")
        self.files.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.ledger.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self.connection() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1, 2):
                raise RuntimeError(f"Unsupported database schema: {version}")
            db.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS accounts (
                    id TEXT PRIMARY KEY, login TEXT UNIQUE NOT NULL, password TEXT NOT NULL,
                    role TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    token TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES accounts(id),
                    expires REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS login_limits (
                    key TEXT PRIMARY KEY, attempts INTEGER NOT NULL, expires REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES accounts(id),
                    state TEXT NOT NULL, created REAL NOT NULL, finished REAL,
                    attempt INTEGER NOT NULL DEFAULT 0, lease REAL, error TEXT
                );
                CREATE INDEX IF NOT EXISTS jobs_queue ON jobs(state, created);
                CREATE INDEX IF NOT EXISTS jobs_owner ON jobs(owner_id, created);
                CREATE TABLE IF NOT EXISTS api_keys (
                    id TEXT PRIMARY KEY, owner_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                    name TEXT NOT NULL, token_hash TEXT UNIQUE NOT NULL, prefix TEXT NOT NULL,
                    submit INTEGER NOT NULL, read INTEGER NOT NULL, created REAL NOT NULL,
                    expires REAL NOT NULL, last_used REAL, revoked REAL
                );
                CREATE INDEX IF NOT EXISTS api_keys_owner ON api_keys(owner_id, created);
                CREATE TABLE IF NOT EXISTS api_submissions (
                    owner_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE, submitted REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS api_submissions_owner ON api_submissions(owner_id, submitted);
                CREATE INDEX IF NOT EXISTS api_submissions_age ON api_submissions(submitted);
                CREATE TABLE IF NOT EXISTS inputs (
                    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
                    slot INTEGER NOT NULL, name TEXT NOT NULL, suffix TEXT NOT NULL,
                    PRIMARY KEY(job_id, slot)
                );
                CREATE TABLE IF NOT EXISTS invitations (
                    id TEXT PRIMARY KEY, login TEXT NOT NULL, token TEXT UNIQUE NOT NULL,
                    issued_by TEXT NOT NULL REFERENCES accounts(id), created REAL NOT NULL,
                    expires REAL NOT NULL, redeemed REAL, revoked REAL
                );
                CREATE INDEX IF NOT EXISTS invitations_login ON invitations(login, expires);
                PRAGMA user_version=2;
                COMMIT;
            """)

    def claim(self, clock=time.time):
        now = clock()
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                """UPDATE jobs SET state='failed', finished=?, error='Worker interrupted', lease=NULL
                          WHERE state='running' AND lease<=? AND attempt>=?""",
                (now, now, ATTEMPTS),
            )
            db.execute("UPDATE jobs SET state='queued', lease=NULL WHERE state='running' AND lease<=?", (now,))
            return db.execute(
                """UPDATE jobs SET state='running', attempt=attempt+1, lease=? WHERE id=(
                               SELECT id FROM jobs WHERE state='queued' ORDER BY created LIMIT 1)
                               RETURNING *""",
                (now + LEASE,),
            ).fetchone()

    def finish(self, job_id, attempt, error=None, clock=time.time):
        now = clock()
        with self.connection() as db:
            return (
                db.execute(
                    """UPDATE jobs SET state=?, finished=?, lease=NULL, error=?
                              WHERE id=? AND attempt=? AND state='running' AND lease>?""",
                    ("failed" if error else "succeeded", now, error, job_id, attempt, now),
                ).rowcount
                == 1
            )

    def remove(self, job_id, owner_id=None):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            if (
                owner_id is not None
                and not db.execute("SELECT 1 FROM jobs WHERE id=? AND owner_id=?", (job_id, owner_id)).fetchone()
            ):
                return False
            marker = self.ledger / job_id
            with marker.open("ab") as stream:
                os.fsync(stream.fileno())
            if os.name == "posix":
                fd = os.open(self.ledger, os.O_RDONLY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
            db.execute("DELETE FROM jobs WHERE id=?", (job_id,))
        folder = self.files / job_id
        if folder.exists():
            shutil.rmtree(folder)
        return True

    def purge(self, clock=time.time):
        with self.connection() as db:
            db.execute("DELETE FROM sessions WHERE expires<=?", (clock(),))
            db.execute("DELETE FROM login_limits WHERE expires<=?", (clock(),))
            if db.execute("PRAGMA user_version").fetchone()[0] >= 2:
                db.execute("DELETE FROM invitations WHERE expires<=?", (clock() - RETENTION,))
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='api_submissions'").fetchone():
                db.execute("DELETE FROM api_submissions WHERE submitted<=?", (clock() - 3600,))
            expired = {row[0] for row in db.execute("SELECT id FROM jobs WHERE finished<=?", (clock() - RETENTION,))}
            present = {row[0] for row in db.execute("SELECT id FROM jobs")}
        for entry in self.ledger.iterdir():
            try:
                if uuid.UUID(hex=entry.name).hex == entry.name and (
                    entry.name in present or (self.files / entry.name).exists()
                ):
                    expired.add(entry.name)
            except ValueError:
                continue
        for job_id in expired:
            self.remove(job_id)

    def recover_uploads(self):
        with self.connection() as db:
            known = {row[0] for row in db.execute("SELECT id FROM jobs")}
        for entry in self.files.iterdir():
            try:
                valid = uuid.UUID(hex=entry.name).hex == entry.name
            except ValueError:
                continue
            if valid and entry.is_dir() and entry.name not in known:
                self.remove(entry.name)


@contextmanager
def contextmanager_connection(path):
    db = sqlite3.connect(path, timeout=5)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        with db:
            yield db
    finally:
        db.close()
