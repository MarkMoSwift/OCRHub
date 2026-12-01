import uuid

import pytest

from server.snapshot import backup, restore
from server.store import RETENTION, Store


def test_restore_honors_deletions_and_resumes_from_interrupted_marker(tmp_path):
    store = Store(tmp_path / "data")
    store.initialize()
    keep, remove = uuid.uuid4().hex, uuid.uuid4().hex
    owner = uuid.uuid4().hex
    now = 200_000_000_000
    with store.connection() as db:
        db.execute("INSERT INTO accounts VALUES (?,?,?,?,1)", (owner, "tester", "hash", "admin"))
        for job_id in (keep, remove):
            db.execute(
                "INSERT INTO jobs(id,owner_id,state,created,finished) VALUES (?,?, 'succeeded',?,?)",
                (job_id, owner, now, now),
            )
    for job_id in (keep, remove):
        folder = store.files / job_id
        folder.mkdir()
        (folder / "result.txt").write_text("sample", encoding="utf-8")

    snapshot = tmp_path / "snapshot"
    backup(store, snapshot)
    store.remove(remove, owner)
    (store.root / ".restore-pending").touch()
    with pytest.raises(RuntimeError, match="interrupted restore"):
        store.initialize()
    restore(store, snapshot)
    store.initialize()
    assert not (store.files / remove).exists()
    store.purge(clock=lambda: now + RETENTION - 1)
    assert (store.files / keep / "result.txt").exists()
    store.purge(clock=lambda: now + RETENTION)
    assert not (store.files / keep).exists()
