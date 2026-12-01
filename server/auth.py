"""Local administrator credentials and revocable browser sessions."""

import getpass
import hmac
import json
import secrets
import time
import uuid

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import HTTPException, Request

from .store import Store, digest

COOKIE = "prismocr_session"
PASSWORDS = PasswordHasher(time_cost=2, memory_cost=19456, parallelism=1)
DUMMY_PASSWORD = PASSWORDS.hash(secrets.token_urlsafe(32))
SESSION_SECONDS = 8 * 60 * 60


def csrf(token: str) -> str:
    return hmac.digest(token.encode(), b"prismocr-csrf-v1", "sha256").hex()


async def authenticate_json(request: Request, *, browser_verification=False):
    if browser_verification and request.headers.get("x-prismocr-login") != "1":
        raise HTTPException(403, "Login verification required")
    if request.headers.get("content-type", "").split(";")[0] != "application/json":
        raise HTTPException(403 if browser_verification else 415, "JSON request required")
    data = bytearray()
    async for block in request.stream():
        if len(data) + len(block) > 4096:
            raise HTTPException(413, "Request too large")
        data.extend(block)
    try:
        fields = json.loads(data)
        if not isinstance(fields, dict):
            raise ValueError
    except ValueError:
        raise HTTPException(400, "Invalid request data") from None
    return fields


def utf8_text(value, minimum, maximum):
    if not isinstance(value, str) or not minimum <= len(value) <= maximum:
        return False
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def verify_login(store: Store, login: str, password: str, client: str, clock=time.time):
    now = clock()
    login = login.strip().casefold()
    keys = (digest(f"account:{login}"), digest(f"client:{client}"))
    with store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        for key, limit in zip(keys, (8, 40), strict=True):
            row = db.execute(
                """INSERT INTO login_limits VALUES (?,1,?) ON CONFLICT(key) DO UPDATE SET
                                attempts=CASE WHEN expires>? THEN attempts+1 ELSE 1 END,
                                expires=CASE WHEN expires>? THEN expires ELSE excluded.expires END
                                RETURNING attempts""",
                (key, now + 300, now, now),
            ).fetchone()
            if row[0] > limit:
                raise HTTPException(429, "Too many login attempts", headers={"Retry-After": "300"})
        account = db.execute("SELECT * FROM accounts WHERE login=? AND enabled=1", (login,)).fetchone()
    try:
        PASSWORDS.verify(account["password"] if account else DUMMY_PASSWORD, password)
    except VerificationError:
        return None
    if account is None:
        return None
    token = secrets.token_urlsafe(32)
    with store.connection() as db:
        issued = db.execute(
            """INSERT INTO sessions SELECT ?,id,? FROM accounts WHERE id=? AND enabled=1 AND password=?""",
            (digest(token), now + SESSION_SECONDS, account["id"], account["password"]),
        )
        if not issued.rowcount:
            return None
        db.execute("DELETE FROM login_limits WHERE key=?", (keys[0],))
    return token, account["role"]


def principal(request: Request, *, mutation=False):
    token = request.cookies.get(COOKIE, "")
    if not token or len(token) > 128:
        raise HTTPException(401, "Login required")
    with request.app.state.store.connection() as db:
        account = db.execute(
            """SELECT a.id,a.login,a.role FROM accounts a JOIN sessions s ON s.owner_id=a.id
                              WHERE s.token=? AND s.expires>? AND a.enabled=1""",
            (digest(token), time.time()),
        ).fetchone()
    if account is None:
        raise HTTPException(401, "Login required")
    if mutation:
        supplied = request.headers.get("x-csrf-token", "")
        if not supplied.isascii() or not hmac.compare_digest(supplied, csrf(token)):
            raise HTTPException(403, "Invalid CSRF token")
    return account


def create_admin(store: Store, login: str, password: str):
    login = login.strip().casefold()
    if not 1 <= len(login) <= 254 or not 12 <= len(password) <= 256:
        raise ValueError("Provide a login and a password of 12–256 characters")
    store.initialize()
    password_hash = PASSWORDS.hash(password)
    with store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM accounts LIMIT 1").fetchone():
            raise ValueError("The first account has already been created")
        db.execute(
            "INSERT INTO accounts(id,login,password,role) VALUES (?,?,?,'admin')",
            (uuid.uuid4().hex, login, password_hash),
        )


def prompt_admin(store: Store):
    login = input("Administrator login: ")
    password = getpass.getpass("Password: ")
    if password != getpass.getpass("Repeat password: "):
        raise ValueError("Passwords do not match")
    create_admin(store, login, password)
