"""Optional passcode protection (HMAC-signed HttpOnly session cookie) for public deployments."""

from __future__ import annotations

import hashlib
import hmac
import os
import time
from collections import defaultdict

from fastapi import Request, Response

COOKIE_NAME = "jp_radar_session"
SESSION_MAX_AGE = 60 * 60 * 24 * 30  # 30 days
RATE_WINDOW_SEC = 300
MAX_FAILED_ATTEMPTS = 10

_failed_attempts: dict[str, list[float]] = defaultdict(list)


def get_configured_passcode() -> str:
    return (os.environ.get("APP_PASSCODE") or "").strip()


def is_auth_enabled() -> bool:
    return bool(get_configured_passcode())


def _sign_token(passcode: str, issued_at: int) -> str:
    secret = hashlib.sha256(f"jp-stock-radar-v1:{passcode}".encode("utf-8")).digest()
    msg = f"{issued_at}".encode("utf-8")
    sig = hmac.new(secret, msg, hashlib.sha256).hexdigest()
    return f"{issued_at}.{sig}"


def verify_session_token(token: str | None) -> bool:
    passcode = get_configured_passcode()
    if not passcode:
        return True
    if not token or "." not in token:
        return False
    parts = token.split(".", 1)
    try:
        issued_at = int(parts[0])
    except ValueError:
        return False
    now = int(time.time())
    if issued_at > now + 60 or (now - issued_at) > SESSION_MAX_AGE:
        return False
    expected = _sign_token(passcode, issued_at)
    return hmac.compare_digest(token, expected)


def is_request_authenticated(request: Request) -> bool:
    if not is_auth_enabled():
        return True
    token = request.cookies.get(COOKIE_NAME)
    return verify_session_token(token)


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def check_rate_limit(request: Request) -> int:
    """Return remaining cooldown seconds if IP is rate-limited, else 0."""
    ip = _client_ip(request)
    now = time.time()
    recent = [ts for ts in _failed_attempts[ip] if now - ts < RATE_WINDOW_SEC]
    _failed_attempts[ip] = recent
    if len(recent) >= MAX_FAILED_ATTEMPTS:
        return max(1, int(RATE_WINDOW_SEC - (now - recent[0])))
    return 0


def record_failed_attempt(request: Request) -> None:
    ip = _client_ip(request)
    _failed_attempts[ip].append(time.time())


def clear_failed_attempts(request: Request) -> None:
    ip = _client_ip(request)
    _failed_attempts.pop(ip, None)


def verify_passcode_input(candidate: str) -> bool:
    passcode = get_configured_passcode()
    if not passcode:
        return True
    return hmac.compare_digest(candidate.strip(), passcode)


def set_auth_cookie(response: Response, request: Request) -> None:
    passcode = get_configured_passcode()
    token = _sign_token(passcode, int(time.time()))
    proto = request.headers.get("x-forwarded-proto") or request.url.scheme
    is_https = proto == "https"
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        max_age=SESSION_MAX_AGE,
        httponly=True,
        secure=is_https,
        samesite="lax",
        path="/",
    )


def clear_auth_cookie(response: Response) -> None:
    response.delete_cookie(key=COOKIE_NAME, path="/")
