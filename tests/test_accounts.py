"""Check invitation lifecycles, role boundaries, and v1 migration."""

import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import httpx
from fastapi.testclient import TestClient

from server.auth import COOKIE, create_admin
from server.prismocr import create_app
from server.snapshot import backup, restore
from server.store import Store, digest

PASSWORD = "test-password-123"
BASE = "/test/ocr/api"
VERIFICATION = {"X-PrismOCR-Login": "1"}


def login(client, user):
    response = client.post(BASE + "/session", json={"login": user, "password": PASSWORD}, headers=VERIFICATION)
    assert response.status_code == 200, response.text
    return {"X-CSRF-Token": response.json()["csrf"]}


def issue(client, headers, user):
    response = client.post(BASE + "/admin/invitations", json={"login": user}, headers=headers)
    assert response.status_code == 201
    return response.json()


def redeem(client, user, code):
    return client.post(
        BASE + "/invitations/redeem",
        json={"login": user, "code": code, "password": PASSWORD},
        headers=VERIFICATION,
    )


def submit(client, headers):
    response = client.post(
        BASE + "/jobs", files={"files": ("private.png", b"\x89PNG\r\n\x1a\n")}, headers=headers
    )
    assert response.status_code == 202
    return response.headers["location"]


def wait_for_result(client, path):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        details = client.get(path).json()
        if details["state"] == "succeeded":
            return
        assert details["state"] in {"queued", "running"}
        time.sleep(0.1)
    raise AssertionError("Mock OCR did not finish")


def test_invitation_roles_usage_and_session_revocation(tmp_path):
    worker = httpx.AsyncClient(
        base_url="http://worker",
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"pages": ["sample text"]})),
    )
    app = create_app(tmp_path, "/test/ocr", worker)
    with (
        TestClient(app) as admin,
        closing(TestClient(app)) as alice,
        closing(TestClient(app)) as bob,
        closing(TestClient(app)) as stranger,
    ):
        store = app.state.store
        create_admin(store, "owner", PASSWORD)
        admin_csrf = login(admin, "owner")
        assert admin.get(BASE + "/session").json()["role"] == "admin"
        assert stranger.get(BASE + "/admin/accounts").status_code == 401
        assert admin.post(BASE + "/admin/invitations", json={"login": "alice"}).status_code == 403
        for name, user in (("alice", alice), ("bob", bob)):
            invite = issue(admin, admin_csrf, name)
            assert redeem(stranger, "different", invite["code"]).status_code == 400
            assert redeem(user, name.upper(), invite["code"]).status_code == 204
            assert redeem(stranger, name, invite["code"]).status_code == 400
        alice_csrf, bob_csrf = login(alice, "alice"), login(bob, "bob")
        assert alice.get(BASE + "/session").json()["role"] == "user"
        assert alice.get(BASE + "/admin/accounts").status_code == 403
        assert alice.get(BASE + "/admin/invitations").status_code == 403
        assert alice.post(BASE + "/admin/invitations", json={"login": "x"}, headers=alice_csrf).status_code == 403
        alice_job, bob_job = submit(alice, alice_csrf), submit(bob, bob_csrf)
        for user, path, other in ((alice, alice_job, bob), (bob, bob_job, alice)):
            wait_for_result(user, path)
            assert "sample text" in user.get(path + "/text/0").text
            assert user.get(path + "/download").status_code == 200
            for wrong in (admin, other):
                for suffix in ("", "/text/0", "/download", "/logs"):
                    assert wrong.get(path + suffix).status_code == 404
        assert admin.delete(alice_job, headers=admin_csrf).status_code == 404

        # Retained failures contribute a safe category; raw errors and file data stay private.
        with store.connection() as db:
            owner = db.execute("SELECT id FROM accounts WHERE login='bob'").fetchone()[0]
            db.execute(
                "INSERT INTO jobs(id,owner_id,state,created,error) VALUES (?,?, 'failed',?,?)",
                ("synthetic-failure", owner, time.time(), "private customer filename"),
            )
        summary = admin.get(BASE + "/admin/accounts").json()
        users = {item["login"]: item for item in summary}
        assert users["alice"]["jobs"] == {"succeeded": 1}
        assert users["bob"]["files"] == 1
        assert users["bob"]["errors"] == {"other": 1}
        assert "private" not in str(summary) and "sample text" not in str(summary)
        bob_path = BASE + "/admin/accounts/" + users["bob"]["id"]
        owner_path = BASE + "/admin/accounts/" + users["owner"]["id"]
        assert admin.patch(owner_path, json={"enabled": False}, headers=admin_csrf).status_code == 404
        assert alice.patch(bob_path, json={"enabled": False}, headers=alice_csrf).status_code == 403
        assert admin.patch(bob_path, json={"enabled": False}).status_code == 403
        original_cookie = bob.cookies.get(COOKIE)
        assert admin.patch(bob_path, json={"enabled": False}, headers=admin_csrf).status_code == 204
        assert bob.get(BASE + "/jobs").status_code == 401
        credentials = {"login": "bob", "password": PASSWORD}
        assert bob.post(BASE + "/session", json=credentials, headers=VERIFICATION).status_code == 401
        assert admin.patch(bob_path, json={"enabled": True}, headers=admin_csrf).status_code == 204
        assert bob.cookies.get(COOKIE) == original_cookie
        assert bob.get(bob_job).status_code == 401
        login(bob, "bob")
        assert bob.get(bob_job).status_code == 200


def test_expired_revoked_hashed_and_concurrent_invitations(tmp_path):
    app = create_app(tmp_path, "/test/ocr")
    with TestClient(app) as admin, closing(TestClient(app)) as stranger:
        store = app.state.store
        create_admin(store, "owner", PASSWORD)
        csrf = login(admin, "owner")
        pending = issue(admin, csrf, "new-user")
        assert admin.post(BASE + "/admin/invitations", json={"login": "NEW-USER"}, headers=csrf).status_code == 409
        with store.connection() as db:
            assert db.execute("SELECT token FROM invitations").fetchone()[0] == digest(pending["code"])
        assert pending["code"] not in admin.get(BASE + "/admin/invitations").text
        assert admin.delete(BASE + "/admin/invitations/" + pending["id"], headers=csrf).status_code == 204
        assert redeem(stranger, "new-user", pending["code"]).status_code == 400
        expired = issue(admin, csrf, "new-user")
        with store.connection() as db:
            db.execute("UPDATE invitations SET expires=? WHERE id=?", (time.time() - 1, expired["id"]))
        assert redeem(stranger, "new-user", expired["code"]).status_code == 400

        ready = issue(admin, csrf, "new-user")
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda _: redeem(stranger, "new-user", ready["code"]), range(2)))
        assert sorted(response.status_code for response in responses) == [204, 400]
        listing = {row["id"]: row["status"] for row in admin.get(BASE + "/admin/invitations").json()}
        assert listing == {pending["id"]: "revoked", expired["id"]: "expired", ready["id"]: "redeemed"}


def test_v1_migration_and_snapshot_rollback(tmp_path):
    store = Store(tmp_path / "data")
    create_admin(store, "first-admin", PASSWORD)
    with store.connection() as db:
        owner = db.execute("SELECT id FROM accounts").fetchone()[0]
        db.execute("DROP TABLE invitations")
        db.execute("PRAGMA user_version=1")
        db.execute(
            "INSERT INTO jobs(id,owner_id,state,created) VALUES (?,?,'succeeded',?)",
            ("old-job", owner, time.time()),
        )
    original = tmp_path / "pre-upgrade"
    backup(store, original)

    app = create_app(store.root, "/test/ocr")
    with TestClient(app) as admin:
        csrf = login(admin, "first-admin")
        assert admin.get(BASE + "/jobs/old-job").status_code == 200
        with store.connection() as db:
            assert db.execute("PRAGMA user_version").fetchone()[0] == 2
            assert db.execute("SELECT owner_id FROM jobs").fetchone()[0] == owner
        invite = issue(admin, csrf, "restore-test")

    v2 = tmp_path / "post-upgrade"
    backup(store, v2)
    restore(store, v2)
    with store.connection() as db:
        assert not db.execute("SELECT 1 FROM sessions").fetchone()
        assert not db.execute("SELECT 1 FROM invitations WHERE id=?", (invite["id"],)).fetchone()

    restore(store, original)
    with store.connection() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 1
        assert db.execute("SELECT owner_id FROM jobs").fetchone()[0] == owner
    with TestClient(create_app(store.root, "/test/ocr")) as admin:
        login(admin, "first-admin")
        assert admin.get(BASE + "/jobs/old-job").status_code == 200
        assert admin.get(BASE + "/admin/invitations").json() == []
