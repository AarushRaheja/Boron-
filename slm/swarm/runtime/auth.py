"""Sign-up, sign-in, sign-out. Passwords are scrypt hashes and session tokens are stored hashed."""

import hashlib
import hmac
import secrets

import asyncpg
from fastapi import APIRouter, Request
from src.errors import Fail

router = APIRouter(prefix="/auth", tags=["auth"])


def _hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1).hex()


def _digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


async def _credentials(request):
    try:
        body = await request.json()
        email, password = body["email"], body["password"]
    except (ValueError, KeyError, TypeError):
        raise Fail(422, "email and password are required") from None
    if not (isinstance(email, str) and "@" in email and isinstance(password, str) and len(password) >= 8):
        raise Fail(422, "give an email address and a password of at least 8 characters")
    return email.lower(), password


async def _start(pool, user_id):
    token = secrets.token_urlsafe(32)
    await pool.execute("INSERT INTO app_sessions (token_hash, user_id) VALUES ($1, $2)", _digest(token), user_id)
    return {"token": token}


@router.post("/signup", status_code=201)
async def signup(request: Request):
    email, password = await _credentials(request)
    salt = secrets.token_hex(16)
    pool = request.app.state.pool
    try:
        uid = await pool.fetchval("INSERT INTO app_users (email, salt, password_hash) VALUES ($1, $2, $3) RETURNING id",
                                  email, salt, _hash(password, salt))
    except asyncpg.UniqueViolationError:
        raise Fail(409, "that email is taken") from None
    return await _start(pool, uid)


@router.post("/login")
async def login(request: Request):
    email, password = await _credentials(request)
    pool = request.app.state.pool
    row = await pool.fetchrow("SELECT id, salt, password_hash FROM app_users WHERE email = $1", email)
    if row is None or not hmac.compare_digest(_hash(password, row["salt"]), row["password_hash"]):
        raise Fail(401, "wrong email or password")
    return await _start(pool, row["id"])


@router.post("/logout", status_code=204)
async def logout(request: Request):
    await request.app.state.pool.execute("DELETE FROM app_sessions WHERE token_hash = $1", _digest(bearer(request)))


def bearer(request):
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise Fail(401, "sign in first")
    return token


async def current_user(request: Request):
    uid = await request.app.state.pool.fetchval("SELECT user_id FROM app_sessions WHERE token_hash = $1",
                                                _digest(bearer(request)))
    if uid is None:
        raise Fail(401, "sign in first")
    return uid
