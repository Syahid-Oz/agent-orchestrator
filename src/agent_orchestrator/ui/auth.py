"""Auth helpers for the local web UI."""

from __future__ import annotations

import hmac
from typing import Optional

from fastapi import HTTPException, Request


def extract_token(request: Request) -> Optional[str]:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    t = request.headers.get("x-auth-token")
    if t:
        return t.strip()
    # HttpOnly SameSite cookie
    c = request.cookies.get("ao_token")
    if c:
        return c.strip()
    return None


def check_token(provided: Optional[str], expected: str) -> bool:
    if not provided:
        return False
    return hmac.compare_digest(provided, expected)


def require_token(request: Request, expected: str) -> None:
    if not check_token(extract_token(request), expected):
        raise HTTPException(status_code=401, detail="unauthorized")