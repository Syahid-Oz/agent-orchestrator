"""Security helpers for the local web UI."""

from __future__ import annotations

import html
import os
from typing import Any, Set

SECRET_KEY_HINTS = (
    "token",
    "secret",
    "password",
    "api_key",
    "apikey",
    "authorization",
    "cookie",
    "private_key",
    "access_key",
    "client_secret",
)


def _secret_env_values(extra: Set[str]) -> Set[str]:
    out: Set[str] = set(extra)
    for key, value in os.environ.items():
        kl = key.lower()
        if value and any(hint in kl for hint in SECRET_KEY_HINTS):
            out.add(value)
    return out


def redact(obj: Any, secrets: Set[str] | None = None) -> Any:
    """Remove secret-looking keys and redact secret values in strings."""
    sec = secrets or set()
    if isinstance(obj, dict):
        result: dict = {}
        for key, value in obj.items():
            kl = str(key).lower()
            if any(hint in kl for hint in SECRET_KEY_HINTS):
                result[key] = "[redacted]"
            else:
                result[key] = redact(value, sec)
        return result
    if isinstance(obj, list):
        return [redact(item, sec) for item in obj]
    if isinstance(obj, str):
        for secret in sec:
            if secret and secret in obj:
                obj = obj.replace(secret, "[redacted]")
        return obj
    return obj


def escape_html(value: Any) -> str:
    return html.escape(str(value), quote=True)


def security_headers(nonce: str) -> dict:
    csp = (
        "default-src 'self'; "
        f"script-src 'self' 'nonce-{nonce}'; "
        f"style-src 'self' 'nonce-{nonce}'; "
        "img-src 'self' data:; "
        "connect-src 'self'; "
        "frame-ancestors 'none'; "
        "base-uri 'self'; "
        "form-action 'self'"
    )
    return {
        "Content-Security-Policy": csp,
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer",
        "Permissions-Policy": "geolocation=(), microphone=(), camera=()",
        "Cross-Origin-Opener-Policy": "same-origin",
        "Cross-Origin-Resource-Policy": "same-origin",
    }