import base64
import logging
import sqlite3
import time
from contextlib import closing
from io import BytesIO
from zipfile import ZipFile

import httpx
import pytest
from fastapi.testclient import TestClient

from server.api_keys import SUBMISSIONS_PER_HOUR
from server.auth import PASSWORDS, create_admin
from server.prismocr import create_app
from server.snapshot import backup, restore
from server.store import Store, digest

PASSWORD = "test-password-123"
PNG = b"\x89PNG\r\n\x1a\n"


def sign_in(client, api, login):
    result = client.post(api + "/session", json={"login": login, "password": PASSWORD},
                         headers={"X-PrismOCR-Login": "1"})
    assert result.status_code == 200
    return {"X-CSRF-Token": result.json()["csrf"]}


def issue(client, api, csrf, scopes=("submit", "read")):
    result = client.post(api + "/keys", headers=csrf,
                         json={"name": "Automation", "scopes": list(scopes), "expires_in_days": 2})
    assert result.status_code == 201, result.text
    meta = result.json()
    return meta, {"Authorization": "Bearer " + meta["key"]}


@pytest.mark.parametrize("base", ["", "/nested/ocr"])
def test_key_browser_and_owned_jobs(tmp_path, caplog, base):
    api = base + "/api"
    pdf = b"%PDF-1.4\nsynthetic fixture"
    payload = {"pages": ["fixture result"], "searchable_pdf": base64.b64encode(pdf).decode()}
    worker = httpx.AsyncClient(base_url="http://worker", transport=httpx.MockTransport(
        lambda _: httpx.Response(200, json=payload)))
    app = create_app(tmp_path, base, worker)
    with (TestClient(app) as alice, closing(TestClient(app)) as bob, closing(TestClient(app)) as external):
        store = app.state.store
        create_admin(store, "alice", PASSWORD)
        with store.connection() as db:
            db.execute("INSERT INTO accounts(id,login,password,role) VALUES ('bob','bob',?,'user')",
                       (PASSWORDS.hash(PASSWORD),))
        alice_csrf, bob_csrf = sign_in(alice, api, "alice"), sign_in(bob, api, "bob")
        assert alice.post(api + "/keys", json={}).status_code == 403
        key, bearer = issue(alice, api, alice_csrf)
        key_path = f"{api}/keys/{key['id']}"
        assert key["key"].startswith(key["prefix"])
        assert key["key"] not in alice.get(api + "/keys").text
        assert bob.get(api + "/keys").json() == []
        assert bob.patch(key_path, headers=bob_csrf, json={"name": "wrong"}).status_code == 404
        assert bob.delete(key_path, headers=bob_csrf).status_code == 404
        assert alice.patch(key_path, headers=alice_csrf, json={"name": "New name"}).json()["name"] == "New name"
        _, bob_bearer = issue(bob, api, bob_csrf)
        _, read_only = issue(alice, api, alice_csrf, ("read",))
        _, submit_only = issue(alice, api, alice_csrf, ("submit",))
        jobs = api + "/v1/jobs"
        assert alice.post(jobs, headers=alice_csrf).status_code == 401
        assert external.get(api + "/keys", headers=bearer).status_code == 401
        assert external.get(jobs + "/unknown", headers={"Authorization": "Bearer invalid"}).status_code == 401
        assert external.post(jobs, headers=read_only).status_code == 403
        caplog.set_level(logging.INFO, logger="uvicorn.error.ocr_api")
        created = external.post(jobs, headers=bearer, files={"files": ("fixture.pdf", pdf)})
        assert created.status_code == 202
        location = created.headers["location"]
        assert location == jobs + "/" + created.json()["id"]
        assert external.get(location, headers=submit_only).status_code == 403
        end = time.monotonic() + 6
        while time.monotonic() < end:
            result = external.get(location, headers=read_only)
            assert result.status_code == 200
            if result.json()["state"] == "succeeded":
                break
            time.sleep(0.1)
        else:
            pytest.fail("Worker did not finish")
        assert "fixture result" in external.get(location + "/text/0", headers=bearer).text
        assert result.json()["files"][0]["searchable_pdf"] is True
        download = external.get(location + "/searchable-pdf/0", headers=bearer)
        assert download.content == pdf and download.headers["content-type"] == "application/pdf"
        assert "attachment" in download.headers["content-disposition"]
        assert external.get(location + "/searchable-pdf/1", headers=bearer).status_code == 404
        archive = external.get(location + "/download", headers=bearer)
        assert archive.status_code == 200
        with ZipFile(BytesIO(archive.content)) as bundle:
            assert b"fixture result" in bundle.read(bundle.namelist()[0])
        for suffix in ("", "/text/0", "/download", "/searchable-pdf/0"):
            assert external.get(location + suffix, headers=bob_bearer).status_code == 404
        assert external.delete(location, headers=bearer).status_code == 405
        assert external.get(location.replace("/v1/", "/"), headers=bearer).status_code == 401
        assert alice.get(location.replace("/v1/", "/")).status_code == 200
        assert any(item["last_used"] for item in alice.get(api + "/keys").json())
        assert key["id"] in caplog.text and key["key"] not in caplog.text
        with store.connection() as db:
            row = db.execute("SELECT token_hash FROM api_keys WHERE id=?", (key["id"],)).fetchone()
            assert row[0] == digest(key["key"])
            db.execute("UPDATE api_keys SET expires=0 WHERE id=?", (key["id"],))
        assert external.get(location, headers=bearer).status_code == 401
        assert alice.delete(key_path, headers=alice_csrf).status_code == 204
        assert alice.patch(api + "/admin/accounts/bob", headers=alice_csrf, json={"enabled": False}).status_code == 204
        assert external.get(location, headers=bob_bearer).status_code == 401
        assert alice.patch(api + "/admin/accounts/bob", headers=alice_csrf, json={"enabled": True}).status_code == 204
        assert external.get(location, headers=bob_bearer).status_code == 401


def test_throttle_revoke_and_restore(tmp_path):
    root = tmp_path / "live"
    app = create_app(root, "")
    with TestClient(app) as client:
        store = app.state.store
        create_admin(store, "operator", PASSWORD)
        csrf = sign_in(client, "/api", "operator")
        key, bearer = issue(client, "/api", csrf)
        key_path = "/api/keys/" + key["id"]
        with store.connection() as db:
            account = db.execute("SELECT id FROM accounts").fetchone()[0]
            db.executemany("INSERT INTO api_submissions VALUES (?,?)", [(account, time.time())] * SUBMISSIONS_PER_HOUR)
        rejected = client.post("/api/v1/jobs", headers=bearer, files={"files": ("fixture.png", PNG)})
        assert rejected.status_code == 429 and int(rejected.headers["retry-after"]) > 0
        assert not list(store.files.iterdir())
        backup(store, tmp_path / "backup")
        with Store(tmp_path / "backup").connection() as db:
            assert db.execute("SELECT count(*) FROM api_keys").fetchone()[0] == 0
        raw = tmp_path / "raw"
        raw.mkdir()
        (raw / "jobs").mkdir()
        with store.connection() as db, closing(sqlite3.connect(raw / store.database.name)) as target:
            db.backup(target)
        assert client.delete(key_path, headers=csrf).status_code == 204
        assert client.get("/api/v1/jobs/unknown", headers=bearer).status_code == 401
    restore(store, raw)
    with TestClient(app) as client:
        assert client.get("/api/v1/jobs/unknown", headers=bearer).status_code == 401
