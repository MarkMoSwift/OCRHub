"""Offline backup and restore of the web volume; the deletion ledger stays live."""

import argparse
import os
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from .store import Store


def discard_api_keys(db):
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='api_keys'").fetchone():
        db.execute("DELETE FROM api_keys")


def backup(store: Store, destination: Path):
    if (store.root / ".restore-pending").exists():
        raise RuntimeError("Finish the interrupted restore before taking a backup")
    destination.mkdir(mode=0o700)
    with store.connection() as source, closing(sqlite3.connect(destination / store.database.name)) as target:
        source.backup(target)
        with target:
            discard_api_keys(target)
    shutil.copytree(store.files, destination / "jobs")


def restore(store: Store, snapshot: Path):
    with tempfile.TemporaryDirectory(dir=store.root, prefix="restore-") as staging:
        staging = Path(staging)
        incoming = staging / "new"
        incoming.mkdir()
        shutil.copy2(snapshot / store.database.name, incoming / store.database.name)
        shutil.copytree(snapshot / "jobs", incoming / "jobs")
        candidate = Store(incoming)
        candidate.ledger = store.ledger
        with candidate.connection() as db:
            if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("Backup database failed integrity check")
            if db.execute("PRAGMA user_version").fetchone()[0] >= 2:
                db.execute("DELETE FROM invitations WHERE redeemed IS NULL")
            db.execute("DELETE FROM sessions")
            discard_api_keys(db)
            db.execute("UPDATE jobs SET state='queued',lease=NULL WHERE state='running'")
        candidate.purge()
        marker = store.root / ".restore-pending"
        with marker.open("ab") as stream:
            os.fsync(stream.fileno())
        moved = []
        try:
            for name in ("jobs", store.database.name):
                target = store.root / name
                old = staging / name
                had_target = target.exists()
                if had_target:
                    target.replace(old)
                moved.append((target, old, had_target))
                (incoming / name).replace(target)
        except OSError:
            for target, old, had_target in reversed(moved):
                if target.is_dir():
                    shutil.rmtree(target)
                elif target.exists():
                    target.unlink()
                if had_target:
                    old.replace(target)
            raise
        marker.unlink()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("action", choices=("backup", "restore"))
    cli.add_argument("path", type=Path)
    args = cli.parse_args()
    database = Store(Path(os.environ.get("PRISMOCR_DATA", "./data")))
    if args.action == "backup":
        backup(database, args.path)
    else:
        restore(database, args.path)
