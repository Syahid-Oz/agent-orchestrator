"""Real HTTP provider run using HttpAgentAdapter (unsandboxed, network required).

Reads the API key from an env var only (default ORCH_HTTP_API_KEY).
Skips cleanly if that env var is not set.

Run:
    ORCH_HTTP_API_KEY=... ORCH_HTTP_BASE_URL=http://localhost:11434 \\
        python examples/real_run_http_provider.py
"""
from __future__ import annotations

import asyncio
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from agent_orchestrator.adapters.http import HttpAgentAdapter
from agent_orchestrator.config.settings import OrchestratorConfig
from agent_orchestrator.core.engine import Orchestrator
from agent_orchestrator.core.models import TaskSpec
from agent_orchestrator.security.permissions import Permission

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORK = os.path.join(ROOT, "real_run_http_provider_work")

ENV_VAR = os.environ.get("ORCH_HTTP_ENV_VAR", "ORCH_HTTP_API_KEY")
BASE_URL = os.environ.get("ORCH_HTTP_BASE_URL", "http://localhost:11434")
MODEL = os.environ.get("ORCH_HTTP_MODEL", "qwen3:4b-instruct")
ENDPOINT_PATH = os.environ.get("ORCH_HTTP_ENDPOINT_PATH", "/v1/chat/completions")


def skip(msg):
    print(f"[SKIP] {msg}")
    return 0


def main():
    secret = os.environ.get(ENV_VAR)
    if not secret:
        return skip(f"{ENV_VAR} not set; skipping real HTTP provider run")

    if os.path.exists(WORK):
        shutil.rmtree(WORK)
    os.makedirs(WORK, exist_ok=True)

    print("[UNSANDBOXED] using HTTP provider (network required)")
    print(f"env var name used: {ENV_VAR}")
    print(f"base url: {BASE_URL}")
    print(f"model: {MODEL}")

    from urllib.parse import urlsplit
    host = urlsplit(BASE_URL).hostname or ""
    allow_private = host in ("localhost", "127.0.0.1", "::1")

    db_url = f"sqlite:///{os.path.join(WORK, 'orch.db')}"
    cfg = OrchestratorConfig(database_url=db_url)
    orch = Orchestrator(config=cfg, database_url=db_url)

    agent = HttpAgentAdapter(
        "http_agent",
        base_url=BASE_URL,
        auth_env_var=ENV_VAR,
        model=MODEL,
        endpoint_path=ENDPOINT_PATH,
        allowed_hosts={host} if host else None,
        allow_private_targets=allow_private,
        timeout=60,
        max_retries=0,
    )
    orch.register_agent(agent, priority=10, permissions={Permission.NETWORK})

    project = orch.create_project("http-provider-run", "One small HTTP task")
    print(f"project: {project.id}")

    task = orch.create_task(
        project.id,
        TaskSpec(title="Greet", description="Reply with a short greeting (one sentence).", required_capabilities={"code_generation"}),
    )
    orch.assign_task(task.id, "http_agent")

    ex = asyncio.run(orch.run_task(task.id))
    print(f"task: {ex.status.value}")
    if ex.error:
        print(f"error: {ex.error}")
    print("--- raw output ---")
    print(ex.output)
    print("--- end raw output ---")

    return 0 if ex.status.value == "succeeded" else 1


if __name__ == "__main__":
    raise SystemExit(main())
PY