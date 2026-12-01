"""PrismOCR Web service and operator CLI."""

import asyncio
import json
import os
import re
import shutil
import sys
import time
import uuid
from contextlib import asynccontextmanager, suppress
from pathlib import Path

import httpx
from fastapi import APIRouter, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException as StarletteHTTPException

from .auth import COOKIE, SESSION_SECONDS, csrf, principal, prompt_admin, verify_login
from .engine import MAX_BYTES
from .runner import run
from .store import Store, digest
from .utils import safe_filename

WEB = Path(__file__).resolve().parents[1] / "web"
SUFFIXES = {".png": b"\x89PNG\r\n\x1a\n", ".jpg": b"\xff\xd8\xff", ".jpeg": b"\xff\xd8\xff", ".pdf": b"%PDF-"}
PREFIX = re.compile(r"(?:/[A-Za-z0-9_-]+)*\Z")


async def bounded_body(request, limit):
    size = request.headers.get("content-length")
    if size is not None and (not size.isdecimal() or len(size) > 12 or int(size) > limit):
        raise HTTPException(413, "Request too large")
    total = 0
    receive = request.receive

    async def capped_receive():
        nonlocal total
        message = await receive()
        total += len(message.get("body", b""))
        if total > limit:
            # Starlette closes multipart spool files on MultiPartException.
            from starlette.formparsers import MultiPartException

            raise MultiPartException("Request too large")
        return message

    return Request(request.scope, capped_receive)


def create_app(root=None, base=None, worker_client=None):
    base = os.environ.get("PRISMOCR_BASE_PATH", "") if base is None else base
    base = base.rstrip("/")
    if not PREFIX.fullmatch(base):
        raise ValueError("Invalid PRISMOCR_BASE_PATH")
    secure = os.environ.get("PRISMOCR_SECURE_COOKIE", "0") == "1"
    store = Store(Path(root or os.environ.get("PRISMOCR_DATA", "./data")))
    socket = os.environ.get("PRISMOCR_WORKER_SOCKET", "/run/prismocr/worker.sock")

    @asynccontextmanager
    async def lifespan(app):
        store.initialize()
        store.purge()
        store.recover_uploads()
        async with httpx.AsyncClient(
            transport=None if worker_client else httpx.AsyncHTTPTransport(uds=socket),
            base_url="http://worker",
            timeout=90,
        ) as internal:
            app.state.worker = worker_client or internal
            task = asyncio.create_task(run(store, app.state.worker))
            try:
                yield
            finally:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.store = store
    api = APIRouter(prefix=base)

    @app.middleware("http")
    async def response_headers(request, call_next):
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'"
        )
        return response

    @api.get("/", response_class=HTMLResponse)
    def index():
        return (WEB / "prismocr.html").read_text(encoding="utf-8").replace("__PRISMOCR_BASE__", base)

    if base:

        @app.get(base)
        def canonical(request: Request):
            suffix = "?" + request.url.query if request.url.query else ""
            return RedirectResponse(base + "/" + suffix, 308)

    @api.get("/live")
    def live():
        return {"live": True}

    @api.get("/ready")
    async def ready(request: Request):
        try:
            with store.connection() as db:
                db.execute("SELECT 1 FROM jobs LIMIT 1")
            response = await request.app.state.worker.get("/ready", timeout=3)
            response.raise_for_status()
        except (httpx.HTTPError, OSError):
            raise HTTPException(503, "Worker unavailable") from None
        return {"ready": True}

    @api.post("/api/session")
    async def login(request: Request, response: Response):
        if (
            request.headers.get("x-prismocr-login") != "1"
            or request.headers.get("content-type", "").split(";")[0] != "application/json"
        ):
            raise HTTPException(403, "Login verification required")
        data = bytearray()
        async for block in request.stream():
            data.extend(block)
            if len(data) > 2048:
                raise HTTPException(413, "Request too large")
        try:
            fields = json.loads(data)
            username, password = fields["login"], fields["password"]
            if (
                not isinstance(username, str)
                or not isinstance(password, str)
                or len(username) > 254
                or len(password) > 256
            ):
                raise ValueError
        except (TypeError, ValueError, KeyError):
            raise HTTPException(400, "Invalid login data") from None
        token = verify_login(store, username, password, request.client.host if request.client else "unknown")
        if token is None:
            raise HTTPException(401, "Invalid credentials")
        response.set_cookie(
            COOKIE, token, path=base + "/", max_age=SESSION_SECONDS, httponly=True, secure=secure, samesite="strict"
        )
        return {"csrf": csrf(token)}

    @api.get("/api/session")
    def session(request: Request):
        account = principal(request)
        return {"login": account["login"], "csrf": csrf(request.cookies[COOKIE])}

    @api.delete("/api/session", status_code=204)
    def logout(request: Request):
        principal(request, mutation=True)
        with store.connection() as db:
            db.execute("DELETE FROM sessions WHERE token=?", (digest(request.cookies[COOKIE]),))
        response = Response(status_code=204)
        response.delete_cookie(COOKIE, path=base + "/", secure=secure, httponly=True, samesite="strict")
        return response

    def owned(request, job_id):
        account = principal(request)
        with store.connection() as db:
            row = db.execute(
                "SELECT id,state,created,finished,attempt,error FROM jobs WHERE id=? AND owner_id=?",
                (job_id, account["id"]),
            ).fetchone()
        if row is None:
            raise HTTPException(404, "Job not found")
        return dict(row)

    @api.get("/api/jobs")
    def jobs(request: Request):
        account = principal(request)
        with store.connection() as db:
            return [
                dict(row)
                for row in db.execute(
                    """SELECT id,state,created,finished,error FROM jobs
                                                     WHERE owner_id=? ORDER BY created DESC LIMIT 100""",
                    (account["id"],),
                )
            ]

    @api.post("/api/jobs", status_code=202)
    async def upload(request: Request, response: Response):
        owner = principal(request, mutation=True)["id"]
        bounded = await bounded_body(request, MAX_BYTES + 64 * 1024)
        if not request.headers.get("content-type", "").lower().startswith("multipart/form-data;"):
            raise HTTPException(415, "Use multipart/form-data")
        job_id = uuid.uuid4().hex
        folder = store.files / job_id
        folder.mkdir(mode=0o700)
        accepted = False
        try:
            async with bounded.form(max_files=5, max_fields=0) as form:
                files = form.getlist("files")
                if (
                    not files
                    or len(files) != len(form.multi_items())
                    or not all(isinstance(item, UploadFile) for item in files)
                ):
                    raise HTTPException(400, "Select one to five files")
                records = []
                total = 0
                for slot, file in enumerate(files):
                    name = safe_filename(file.filename or "document")[:160]
                    suffix = Path(name).suffix.lower()
                    head = await file.read(8)
                    if suffix not in SUFFIXES or not head.startswith(SUFFIXES[suffix]):
                        raise HTTPException(415, "Unsupported file content")
                    total += len(head)
                    with (folder / f"input-{slot}").open("wb") as output:
                        output.write(head)
                        while chunk := await file.read(128 * 1024):
                            total += len(chunk)
                            if total > MAX_BYTES:
                                raise HTTPException(413, "Request too large")
                            output.write(chunk)
                        output.flush()
                        os.fsync(output.fileno())
                    records.append((job_id, slot, name, suffix))
                with store.connection() as db:
                    db.execute("BEGIN IMMEDIATE")
                    if db.execute("SELECT COUNT(*) FROM jobs WHERE state IN ('queued','running')").fetchone()[0] >= 10:
                        raise HTTPException(429, "The queue is full")
                    db.execute(
                        "INSERT INTO jobs(id,owner_id,state,created) VALUES (?,?,'queued',?)",
                        (job_id, owner, time.time()),
                    )
                    db.executemany("INSERT INTO inputs VALUES (?,?,?,?)", records)
                accepted = True
        except StarletteHTTPException as error:
            if error.detail == "Request too large":
                raise HTTPException(413, error.detail) from error
            raise
        finally:
            if not accepted:
                shutil.rmtree(folder)
        response.headers["Location"] = f"{base}/api/jobs/{job_id}"
        return {"id": job_id}

    @api.get("/api/jobs/{job_id}")
    def detail(request: Request, job_id: str):
        data = owned(request, job_id)
        with store.connection() as db:
            data["files"] = [
                dict(row) for row in db.execute("SELECT slot,name FROM inputs WHERE job_id=? ORDER BY slot", (job_id,))
            ]
        return data

    @api.get("/api/jobs/{job_id}/logs")
    def logs(request: Request, job_id: str):
        data = owned(request, job_id)
        path = store.files / job_id / f"attempt-{data['attempt']}" / "job.log"
        return {
            "status": data["state"],
            "attempt": data["attempt"],
            "error": data["error"],
            "events": path.read_text(encoding="utf-8").splitlines() if path.is_file() else [],
        }

    @api.get("/api/jobs/{job_id}/text/{slot}")
    def text_file(request: Request, job_id: str, slot: int, download: bool = False):
        data = owned(request, job_id)
        path = store.files / job_id / f"attempt-{data['attempt']}" / f"{slot}.txt"
        if data["state"] != "succeeded" or not path.is_file():
            raise HTTPException(404, "Result not found")
        return FileResponse(
            path, media_type="text/plain; charset=utf-8", filename=f"result-{slot + 1}.txt" if download else None
        )

    @api.get("/api/jobs/{job_id}/download")
    def download_zip(request: Request, job_id: str):
        data = owned(request, job_id)
        path = store.files / job_id / f"attempt-{data['attempt']}" / "results.zip"
        if data["state"] != "succeeded" or not path.is_file():
            raise HTTPException(404, "Result not found")
        return FileResponse(path, media_type="application/zip", filename="results.zip")

    @api.delete("/api/jobs/{job_id}", status_code=204)
    def remove(request: Request, job_id: str):
        owner = principal(request, mutation=True)["id"]
        if not store.remove(job_id, owner):
            raise HTTPException(404, "Job not found")
        return Response(status_code=204)

    app.include_router(api)
    app.mount(base + "/static", StaticFiles(directory=WEB), name="static")
    return app


if __name__ == "__main__":
    if sys.argv[1:] != ["init-admin"]:
        raise SystemExit("Usage: python -m server.prismocr init-admin")
    prompt_admin(Store(Path(os.environ.get("PRISMOCR_DATA", "./data"))))
