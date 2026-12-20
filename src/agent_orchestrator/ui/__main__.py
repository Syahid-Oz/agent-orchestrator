"""Run the local web dashboard."""

from __future__ import annotations

import argparse
import os
import secrets
import sys

REMOTE_HOSTS = {"0.0.0.0", "::", "*"}


def _refuse(host: str, allow_remote: bool, token_provided: bool) -> str | None:
    if host in REMOTE_HOSTS:
        if not allow_remote:
            return "refusing to bind to a public address without --allow-remote"
        if not token_provided:
            return "refusing remote bind without an explicit auth token (--token or ORCH_UI_TOKEN)"
    return None


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m agent_orchestrator.ui")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--token", default=os.environ.get("ORCH_UI_TOKEN", ""))
    parser.add_argument("--database-url", default=os.environ.get("ORCH_DATABASE_URL", ""))
    parser.add_argument("--allow-remote", action="store_true")
    args = parser.parse_args()

    token_provided = bool(args.token.strip())
    err = _refuse(args.host, args.allow_remote, token_provided)
    if err:
        print(f"agent-orchestrator ui: {err}", file=sys.stderr)
        return 2

    if not token_provided:
        args.token = secrets.token_urlsafe(32)
        print(f"agent-orchestrator ui: auth token (shown only at startup): {args.token}")

    db_url = args.database_url.strip() or None

    from .app import run

    run(host=args.host, port=args.port, token=args.token, database_url=db_url, allow_remote=args.allow_remote)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())