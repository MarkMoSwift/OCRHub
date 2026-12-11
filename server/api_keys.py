"""Account-owned API credentials and OCR submission limits."""

import math
import re
import secrets
import time
import uuid

from fastapi import APIRouter, HTTPException, Request, Response

from .auth import authenticate_json, principal, utf8_text
from .store import digest

router = APIRouter()
KEY_PATTERN = re.compile(r"ocr_[A-Za-z0-9_-]{43}")
SCOPES = ("submit", "read")
SUBMISSIONS_PER_HOUR = 30
ACTIVE_JOBS_PER_ACCOUNT = 3
KEY_METADATA = """SELECT id,name,prefix,submit,read,created,expires,last_used,
    CASE WHEN revoked IS NOT NULL THEN 'revoked' WHEN expires<=? THEN 'expired' ELSE 'active' END AS status
    FROM api_keys"""


def key_metadata(row):
    fields = dict(row)
    fields["scopes"] = [scope for scope in SCOPES if fields.pop(scope)]
    return fields


def key_name(value):
    if isinstance(value, str):
        value = value.strip()
        if utf8_text(value, 1, 80) and value.isprintable():
            return value
    raise HTTPException(400, "Provide a key name of 1–80 printable characters")


def authenticate_key(db, token_hash, now):
    row = db.execute(
        """SELECT k.id,k.owner_id,k.submit,k.read FROM api_keys k JOIN accounts a ON a.id=k.owner_id
           WHERE k.token_hash=? AND k.revoked IS NULL AND k.expires>? AND a.enabled=1""",
        (token_hash, now),
    ).fetchone()
    if row is None:
        raise HTTPException(401, "Valid API key required", headers={"WWW-Authenticate": "Bearer"})
    return row


def external_actor(request, scope):
    headers = request.headers.getlist("authorization")
    scheme, _, value = headers[0].partition(" ") if len(headers) == 1 else ("", "", "")
    if scheme.lower() != "bearer" or not KEY_PATTERN.fullmatch(value):
        raise HTTPException(401, "Valid API key required", headers={"WWW-Authenticate": "Bearer"})
    token_hash = digest(value)
    now = time.time()
    with request.app.state.store.connection() as db:
        row = authenticate_key(db, token_hash, now)
        request.state.ocr_key_id = row["id"]
        if not row[scope]:
            raise HTTPException(403, "API key lacks required scope")
        db.execute("UPDATE api_keys SET last_used=? WHERE id=? AND (last_used IS NULL OR last_used<?)",
                   (now, row["id"], now))
    request.state.ocr_key_hash = token_hash
    return row["owner_id"]


def reserve_submission(db, token_hash, owner, now):
    if not authenticate_key(db, token_hash, now)["submit"]:
        raise HTTPException(403, "API key lacks required scope")
    window = 3600
    count, oldest = db.execute(
        "SELECT count(*),min(submitted) FROM api_submissions WHERE owner_id=? AND submitted>?",
        (owner, now - window),
    ).fetchone()
    if count >= SUBMISSIONS_PER_HOUR:
        raise HTTPException(429, "Account submission limit reached",
                            headers={"Retry-After": str(max(1, math.ceil(oldest + window - now)))})
    active = db.execute("SELECT count(*) FROM jobs WHERE owner_id=? AND state IN ('queued','running')", (owner,))
    if active.fetchone()[0] >= ACTIVE_JOBS_PER_ACCOUNT:
        raise HTTPException(429, "Account has too many queued or running jobs", headers={"Retry-After": "5"})
    db.execute("INSERT INTO api_submissions VALUES (?,?)", (owner, now))


@router.get("/api/keys")
def list_keys(request: Request):
    owner = principal(request)["id"]
    with request.app.state.store.connection() as db:
        rows = db.execute(KEY_METADATA + " WHERE owner_id=? ORDER BY created DESC,id", (time.time(), owner))
        return [key_metadata(row) for row in rows]


@router.post("/api/keys", status_code=201)
async def create_key(request: Request):
    owner = principal(request, mutation=True)["id"]
    fields = await authenticate_json(request)
    name = key_name(fields.get("name"))
    scopes = fields.get("scopes")
    days = fields.get("expires_in_days")
    if (not isinstance(scopes, list) or not 1 <= len(scopes) <= len(SCOPES)
            or any(scope not in SCOPES for scope in scopes) or len(set(scopes)) != len(scopes)):
        raise HTTPException(400, "Provide one or more distinct API scopes")
    if not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 365:
        raise HTTPException(400, "Key expiration must be 1–365 days")
    now = time.time()
    key_id = uuid.uuid4().hex
    token = "ocr_" + secrets.token_urlsafe(32)
    with request.app.state.store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM accounts WHERE id=? AND enabled=1", (owner,)).fetchone():
            raise HTTPException(401, "Login required")
        if db.execute("SELECT count(*) FROM api_keys WHERE owner_id=?", (owner,)).fetchone()[0] >= 100:
            raise HTTPException(429, "Account key creation limit reached")
        db.execute("""INSERT INTO api_keys(id,owner_id,name,token_hash,prefix,submit,read,created,expires)
                      VALUES (?,?,?,?,?,?,?,?,?)""",
                   (key_id, owner, name, digest(token), token[:12], "submit" in scopes, "read" in scopes,
                    now, now + days * 86400))
        row = db.execute(KEY_METADATA + " WHERE id=?", (now, key_id)).fetchone()
    return {**key_metadata(row), "key": token}


@router.patch("/api/keys/{key_id}")
async def rename_key(request: Request, key_id: str):
    owner = principal(request, mutation=True)["id"]
    name = key_name((await authenticate_json(request)).get("name"))
    with request.app.state.store.connection() as db:
        updated = db.execute("UPDATE api_keys SET name=? WHERE id=? AND owner_id=?", (name, key_id, owner))
        if not updated.rowcount:
            raise HTTPException(404, "API key not found")
        return key_metadata(db.execute(KEY_METADATA + " WHERE id=?", (time.time(), key_id)).fetchone())


@router.delete("/api/keys/{key_id}", status_code=204)
def revoke_key(request: Request, key_id: str):
    owner = principal(request, mutation=True)["id"]
    with request.app.state.store.connection() as db:
        changed = db.execute("UPDATE api_keys SET revoked=COALESCE(revoked,?) WHERE id=? AND owner_id=?",
                             (time.time(), key_id, owner))
        if not changed.rowcount:
            raise HTTPException(404, "API key not found")
    return Response(status_code=204)
