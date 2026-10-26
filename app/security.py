"""Local named accounts; fail-closed authenticated mode and explicit demo mode."""

import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from collections import defaultdict, deque
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from pydantic import BaseModel, Field

from . import db

router = APIRouter(prefix="/api/auth", tags=["Access"])
COOKIE = "qtrace_session"
ROLES = {"inspector", "quality", "engineer"}
_attempts = defaultdict(deque)
_lock = threading.Lock()


def demo_mode():
    return os.getenv("QMS_MODE", "authenticated") == "demo"


def accounts():
    path = os.getenv("QMS_USERS_FILE")
    return json.loads(Path(path).read_text(encoding="utf-8")) if path else {}


def validate_config():
    if os.getenv("QMS_MODE", "authenticated") not in {"demo", "authenticated"}:
        raise RuntimeError("QMS_MODE must be demo or authenticated")
    if demo_mode():
        return
    if len(os.getenv("QMS_SESSION_SECRET", "")) < 32:
        raise RuntimeError(
            "Authenticated mode requires QMS_SESSION_SECRET (32+ characters)"
        )
    users = accounts()
    if not users or any(
        u.get("role") not in ROLES
        or not u.get("password_hash", "").startswith("scrypt$")
        for u in users.values()
    ):
        raise RuntimeError(
            "Configure named accounts in QMS_USERS_FILE using scripts/accounts.py"
        )
    if os.getenv("RESET_ON_START") == "1":
        raise RuntimeError("RESET_ON_START is forbidden in authenticated mode")


def password_hash(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.scrypt(
        password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1
    ).hex()
    return f"scrypt${salt}${digest}"


def serializer():
    return URLSafeTimedSerializer(
        os.environ["QMS_SESSION_SECRET"], salt="qtrace-session-v1"
    )


def identity(request: Request):
    if demo_mode():
        key = request.headers.get("X-Demo-User", "")
        if key not in ROLES:
            raise HTTPException(401, "Select a valid demo role")
        return {"key": key, "username": f"demo:{key}", **db.USERS[key]}
    try:
        data = serializer().loads(request.cookies.get(COOKIE, ""), max_age=8 * 3600)
        account = accounts().get(data["username"])
        if not account or not hmac.compare_digest(
            data["version"],
            hashlib.sha256(account["password_hash"].encode()).hexdigest(),
        ):
            raise ValueError("Revoked session")
        return {
            "key": account["role"],
            "username": data["username"],
            "name": account["name"],
            "role": db.USERS[account["role"]]["role"],
        }
    except (BadSignature, SignatureExpired, KeyError, ValueError):
        raise HTTPException(401, "Sign in to continue") from None


def get_user(request: Request):
    return identity(request)


def require_role(user, *roles):
    if user["key"] not in roles:
        raise HTTPException(403, "This action requires: " + ", ".join(roles))


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=256)


@router.get("/session")
def session(request: Request):
    try:
        user = identity(request)
    except HTTPException:
        user = None
    return {"mode": "demo" if demo_mode() else "authenticated", "user": user}


@router.post("/login")
def login(body: Login, request: Request, response: Response):
    if demo_mode():
        raise HTTPException(409, "Demo mode uses simulated roles")
    address = request.client.host if request.client else "unknown"
    now = time.monotonic()
    with _lock:
        # Bounded memory and process-local throttling; use proxy limits for multiple workers.
        for key in list(_attempts):
            if not _attempts[key] or _attempts[key][-1] < now - 300:
                del _attempts[key]
        attempts = _attempts[address]
        while attempts and attempts[0] < now - 300:
            attempts.popleft()
        if len(attempts) >= 10 or len(_attempts) > 10000:
            raise HTTPException(
                429, "Too many sign-in attempts. Try again in five minutes."
            )
        attempts.append(now)
    account = accounts().get(body.username)
    stored = (
        account["password_hash"] if account else "scrypt$" + "00" * 16 + "$" + "00" * 64
    )
    try:
        valid = hmac.compare_digest(
            password_hash(body.password, stored.split("$")[1]), stored
        )
    except (ValueError, IndexError):
        valid = False
    if not account or not valid:
        raise HTTPException(401, "Invalid username or password")
    token = serializer().dumps(
        {
            "username": body.username,
            "version": hashlib.sha256(stored.encode()).hexdigest(),
        }
    )
    response.set_cookie(
        COOKIE,
        token,
        max_age=8 * 3600,
        httponly=True,
        samesite="strict",
        secure=os.getenv("QMS_COOKIE_SECURE", "1") != "0",
    )
    return {"ok": True}


@router.post("/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE)
    return {"ok": True}
