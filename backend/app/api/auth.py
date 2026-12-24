"""Login sessions: signed, expiring tokens (HMAC-SHA256 with JARVIS_SECRET_KEY)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request

COOKIE = "jarvis_session"
TTL_S = 30 * 24 * 3600
LOGIN_LIMIT, LOGIN_WINDOW_S = 10, 600
_attempts: dict[str, deque[float]] = defaultdict(deque)


def make_token(user_id: int, secret: str, ttl_s: int = TTL_S) -> str:
    payload = f"{user_id}:{int(time.time()) + ttl_s}"
    sig = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return base64.urlsafe_b64encode(f"{payload}:{sig}".encode()).decode()


def read_token(token: str, secret: str) -> int | None:
    try:
        uid, exp, sig = base64.urlsafe_b64decode(token.encode()).decode().split(":")
    except (ValueError, UnicodeDecodeError):
        return None
    good = hmac.new(secret.encode(), f"{uid}:{exp}".encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, good) or int(exp) < time.time():
        return None
    return int(uid)


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "?"


def is_local(request: Request) -> bool:
    return client_ip(request) in ("127.0.0.1", "::1", "localhost")


def check_login_rate(request: Request) -> None:
    q = _attempts[client_ip(request)]
    now = time.time()
    while q and now - q[0] > LOGIN_WINDOW_S:
        q.popleft()
    if len(q) >= LOGIN_LIMIT:
        raise HTTPException(429, "too many login attempts, wait a few minutes")
    q.append(now)


def current_user_id(request: Request) -> int:
    secret = request.app.state.rt.settings.jarvis_secret_key
    token = request.cookies.get(COOKIE, "")
    from_cookie = bool(token)
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        token, from_cookie = auth[7:].strip(), False
    uid = read_token(token, secret) if token else None
    if uid is None:
        raise HTTPException(401, "not logged in")
    if from_cookie and request.method not in ("GET", "HEAD"):
        origin = request.headers.get("origin")
        if origin and origin.split("://", 1)[-1] != request.headers.get("host", ""):
            raise HTTPException(403, "cross-site request refused")
    return uid
