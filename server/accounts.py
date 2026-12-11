"""Invitation-only enrollment and administrator metadata endpoints."""

import re
import secrets
import time
import uuid
from collections import Counter

from fastapi import APIRouter, HTTPException, Request, Response

from .auth import PASSWORDS, authenticate_json, principal, utf8_text
from .store import digest

INVITATION_SECONDS = 24 * 60 * 60
CODE = re.compile(r"[A-Za-z0-9_-]{43}")
ERROR_CATEGORIES = {
    "The document could not be processed within the input limits": "input_limits",
    "OCR timed out": "timeout",
    "Worker interrupted": "worker_interrupted",
}
router = APIRouter()


def administrator(request, *, mutation=False):
    account = principal(request, mutation=mutation)
    if account["role"] != "admin":
        raise HTTPException(403, "Administrator access required")
    return account


def enrollment_login(value):
    if isinstance(value, str):
        value = value.strip().casefold()
        if 1 <= len(value) <= 254 and all(char.isprintable() and not char.isspace() for char in value):
            return value
    raise HTTPException(400, "Provide a login without spaces, up to 254 characters")


@router.get("/api/admin/accounts")
def accounts(request: Request):
    administrator(request)
    store = request.app.state.store
    with store.connection() as db:
        db.execute("BEGIN")
        users = {
            row["id"]: {**dict(row), "jobs": {}, "files": 0, "errors": Counter()}
            for row in db.execute("SELECT id,login,role,enabled FROM accounts ORDER BY login")
        }
        for row in db.execute("""
            SELECT jobs.owner_id,jobs.state,jobs.error,count(*) AS jobs,
                   sum((SELECT count(*) FROM inputs WHERE job_id=jobs.id)) AS files
            FROM jobs GROUP BY jobs.owner_id,jobs.state,jobs.error
        """):
            user = users[row["owner_id"]]
            state = row["state"]
            user["jobs"][state] = user["jobs"].get(state, 0) + row["jobs"]
            user["files"] += row["files"]
            if state == "failed":
                user["errors"][ERROR_CATEGORIES.get(row["error"], "other")] += row["jobs"]
    return list(users.values())


@router.patch("/api/admin/accounts/{account_id}")
async def change_enabled(request: Request, account_id: str):
    administrator(request, mutation=True)
    fields = await authenticate_json(request)
    enabled = fields.get("enabled")
    if not isinstance(enabled, bool):
        raise HTTPException(400, "Provide a boolean enabled status")
    with request.app.state.store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        updated = db.execute("UPDATE accounts SET enabled=? WHERE id=? AND role='user'", (enabled, account_id))
        if not updated.rowcount:
            raise HTTPException(404, "User account not found")
        if not enabled:
            db.execute("DELETE FROM sessions WHERE owner_id=?", (account_id,))
            db.execute("UPDATE api_keys SET revoked=? WHERE owner_id=? AND revoked IS NULL", (time.time(), account_id))
    return Response(status_code=204)


@router.get("/api/admin/invitations")
def invitations(request: Request):
    administrator(request)
    with request.app.state.store.connection() as db:
        now = time.time()
        return [dict(row) for row in db.execute(
            """SELECT id,login,expires,
               CASE WHEN redeemed IS NOT NULL THEN 'redeemed'
                    WHEN revoked IS NOT NULL THEN 'revoked'
                    WHEN expires<=? THEN 'expired' ELSE 'pending' END AS status
               FROM invitations ORDER BY created DESC, id""",
            (now,),
        )]


@router.post("/api/admin/invitations", status_code=201)
async def issue_invitation(request: Request):
    actor = administrator(request, mutation=True)
    login = enrollment_login((await authenticate_json(request)).get("login"))
    code = secrets.token_urlsafe(32)
    invite_id = uuid.uuid4().hex
    with request.app.state.store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        now = time.time()
        if db.execute("SELECT 1 FROM accounts WHERE login=?", (login,)).fetchone():
            raise HTTPException(409, "This login already has an account")
        pending = db.execute(
            """SELECT 1 FROM invitations WHERE login=? AND redeemed IS NULL AND revoked IS NULL AND expires>?""",
            (login, now),
        ).fetchone()
        if pending:
            raise HTTPException(409, "A pending invitation already exists for this login")
        expires = now + INVITATION_SECONDS
        db.execute(
            "INSERT INTO invitations(id,login,token,issued_by,created,expires) VALUES (?,?,?,?,?,?)",
            (invite_id, login, digest(code), actor["id"], now, expires),
        )
    return {"id": invite_id, "login": login, "code": code, "expires": expires}


@router.delete("/api/admin/invitations/{invite_id}", status_code=204)
def revoke_invitation(request: Request, invite_id: str):
    administrator(request, mutation=True)
    with request.app.state.store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        now = time.time()
        result = db.execute(
            """UPDATE invitations SET revoked=COALESCE(revoked,?)
               WHERE id=? AND redeemed IS NULL AND (revoked IS NOT NULL OR expires>?)""",
            (now, invite_id, now),
        )
        if not result.rowcount:
            raise HTTPException(404, "Pending invitation not found")
    return Response(status_code=204)


@router.post("/api/invitations/redeem", status_code=204)
async def redeem_invitation(request: Request):
    fields = await authenticate_json(request, browser_verification=True)
    login = enrollment_login(fields.get("login"))
    code, password = fields.get("code"), fields.get("password")
    if not isinstance(code, str) or not CODE.fullmatch(code):
        raise HTTPException(400, "Invalid or unavailable invitation")
    if not utf8_text(password, 12, 256):
        raise HTTPException(400, "Use a password of 12–256 characters")

    store = request.app.state.store
    token = digest(code)
    available = "token=? AND login=? AND revoked IS NULL AND redeemed IS NULL AND expires>?"
    with store.connection() as db:
        if not db.execute(f"SELECT 1 FROM invitations WHERE {available}", (token, login, time.time())).fetchone():
            raise HTTPException(400, "Invalid or unavailable invitation")
    password_hash = PASSWORDS.hash(password)
    with store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        now = time.time()
        if db.execute("SELECT 1 FROM accounts WHERE login=?", (login,)).fetchone():
            raise HTTPException(400, "Invalid or unavailable invitation")
        consumed = db.execute(
            f"UPDATE invitations SET redeemed=? WHERE {available}", (now, token, login, now)
        )
        if not consumed.rowcount:
            raise HTTPException(400, "Invalid or unavailable invitation")
        db.execute(
            "INSERT INTO accounts(id,login,password,role) VALUES (?,?,?,'user')",
            (uuid.uuid4().hex, login, password_hash),
        )
    return Response(status_code=204)
