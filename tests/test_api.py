"""Exercise the PrismOCR Web entry point and its ownership checks."""

import time

import httpx
import pytest
from fastapi.testclient import TestClient

from server.auth import create_admin
from server.prismocr import create_app


@pytest.fixture
def client(tmp_path):
    worker = httpx.AsyncClient(
        base_url="http://worker",
        transport=httpx.MockTransport(
            lambda request: httpx.Response(
                200, json={"ready": True} if request.url.path == "/ready" else {"pages": ["hello"]}
            )
        ),
    )
    application = create_app(tmp_path, "/test/ocr", worker_client=worker)
    with TestClient(application) as client:
        create_admin(application.state.store, "admin", "test-password-123")
        yield client


def test_prefixed_readiness(client):
    assert client.get("/test/ocr/ready").json() == {"ready": True}
    assert client.get("/ready").status_code == 404
    assert client.get("/test/ocr/", follow_redirects=False).status_code == 200


@pytest.mark.parametrize("base", ["", "/test/ocr"])
def test_workspace_assets_and_cpu_controls(tmp_path, base):
    with TestClient(create_app(tmp_path, base)) as client:
        response = client.get(base + "/")
        assert response.status_code == 200
        page = response.text
        assert f'data-base="{base}"' in page
        assert f'href="{base}/static/styles.css"' in page
        assert f'src="{base}/static/prismocr.js"' in page
        assert '<option value="cpu" selected>' in page
        assert '<option value="gpu" disabled>' in page
        assert 'id="pasteImage" type="button"' in page
        assert '<h1 class="title">PrismOCR</h1>' in page
        assert 'id="themePicker"' in page
        assert 'id="includePageNumbers" type="checkbox" />' in page
        assert 'id="copyPreview" type="button" disabled' in page
        for asset in ("prismocr.js", "styles.css"):
            assert client.get(f"{base}/static/{asset}").status_code == 200


def test_login_requires_non_form_request(client):
    assert client.post("/test/ocr/api/session", data={"login": "admin"}).status_code == 403


def test_upload_requires_session_and_csrf(client):
    base = "/test/ocr/api"
    assert client.post(base + "/jobs", content=b"not multipart").status_code == 401
    credentials = {"login": "admin", "password": "test-password-123"}
    response = client.post(base + "/session", json=credentials, headers={"X-PrismOCR-Login": "1"})
    assert response.status_code == 200
    assert client.post(base + "/jobs").status_code == 403
    csrf = {"X-CSRF-Token": response.json()["csrf"]}
    assert client.post(base + "/jobs", files={"files": ("bad.exe", b"file")}, headers=csrf).status_code == 415
    assert client.get(base + "/jobs/not-a-job").status_code == 404
    items = [("files", (f"item{i}.png", b"\x89PNG\r\n\x1a\n")) for i in range(2)]
    result = client.post(base + "/jobs", files=items, headers=csrf)
    assert result.status_code == 202
    assert len(client.get(result.headers["Location"]).json()["files"]) == 2
    assert client.delete(base + "/session", headers=csrf).status_code == 204
    assert client.get(base + "/jobs").status_code == 401


def test_expired_and_disabled_sessions_cannot_read_jobs(client):
    base = "/test/ocr/api"
    credentials = {"login": "admin", "password": "test-password-123"}
    assert client.post(base + "/session", json=credentials, headers={"X-PrismOCR-Login": "1"}).status_code == 200
    with client.app.state.store.connection() as db:
        db.execute("UPDATE sessions SET expires=0")
    assert client.get(base + "/jobs").status_code == 401
    assert client.post(base + "/session", json=credentials, headers={"X-PrismOCR-Login": "1"}).status_code == 200
    with client.app.state.store.connection() as db:
        db.execute("UPDATE accounts SET enabled=0")
    assert client.get(base + "/jobs").status_code == 401


def test_worker_timeout_records_terminal_failure(tmp_path):
    def worker_reply(request):
        assert 1 <= float(request.url.params["seconds"]) <= 85
        return httpx.Response(504)

    worker = httpx.AsyncClient(base_url="http://worker", transport=httpx.MockTransport(worker_reply))
    app = create_app(tmp_path, worker_client=worker)
    with TestClient(app) as client:
        create_admin(app.state.store, "admin", "test-password-123")
        login = client.post(
            "/api/session", json={"login": "admin", "password": "test-password-123"}, headers={"X-PrismOCR-Login": "1"}
        )
        csrf = {"X-CSRF-Token": login.json()["csrf"]}
        queued = client.post("/api/jobs", files={"files": ("page.png", b"\x89PNG\r\n\x1a\n")}, headers=csrf)
        for _ in range(20):
            job = client.get(queued.headers["location"]).json()
            if job["state"] == "failed":
                break
            time.sleep(0.1)
        assert job["error"] == "OCR timed out"
        assert job["attempt"] == 1
