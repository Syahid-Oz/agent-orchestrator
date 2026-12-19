"""Project-scoped file access guard."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

SENSITIVE_NAMES = {".env", ".env.local", ".env.production", "id_rsa", "id_ed25519", ".git/config"}


class FileAccessError(Exception):
    pass


def _is_sensitive(path: Path) -> bool:
    name = path.name.lower()
    if name in {".env", ".env.local", ".env.production", ".env.development"}:
        return True
    if name.startswith(".env."):
        return True
    if "id_rsa" in name or "id_ed25519" in name:
        return True
    return False


def safe_resolve(base_dir: str, requested: str) -> Path:
    """Resolve requested path within base_dir. Raises FileAccessError on violation."""
    base = Path(base_dir).resolve()
    if not base.exists():
        raise FileAccessError(f"base dir does not exist: {base_dir}")
    # Reject absolute requests that escape base
    req = Path(requested)
    if req.is_absolute():
        # allow only if inside base
        candidate = req.resolve()
    else:
        candidate = (base / req).resolve()
    # ensure within base
    try:
        candidate.relative_to(base)
    except ValueError:
        raise FileAccessError(f"path outside base directory: {requested}")
    # traversal check via resolved
    if ".." in Path(requested).parts:
        # even if resolves inside, block explicit traversal segments
        raise FileAccessError(f"directory traversal not allowed: {requested}")
    if _is_sensitive(candidate):
        raise FileAccessError(f"sensitive file access blocked: {requested}")
    return candidate


def read_file(base_dir: str, requested: str, max_bytes: int = 1_000_000) -> str:
    p = safe_resolve(base_dir, requested)
    if not p.is_file():
        raise FileAccessError(f"not a file: {requested}")
    data = p.read_bytes()
    if len(data) > max_bytes:
        raise FileAccessError("file too large")
    return data.decode("utf-8", errors="replace")


def write_file(base_dir: str, requested: str, content: str) -> None:
    p = safe_resolve(base_dir, requested)
    if _is_sensitive(p):
        raise FileAccessError("sensitive file write blocked")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")
