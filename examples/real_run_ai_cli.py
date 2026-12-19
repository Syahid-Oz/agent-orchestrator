"""Real AI run using the Codex CLI (unsandboxed, network/login required).

Run:
    python examples/real_run_ai_cli.py < /dev/null
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from agent_orchestrator.config.settings import OrchestratorConfig
from agent_orchestrator.core.engine import Orchestrator
from agent_orchestrator.core.models import TaskSpec
from agent_orchestrator.security.permissions import Permission
from agent_orchestrator.adapters.shell import ShellAgentAdapter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORK = os.path.join(ROOT, "real_run_ai_cli_work")

CODEX = "codex"
NEEDED_ENV = {"USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA", "SYSTEMROOT", "TEMP", "TMP", "PATH", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "SSL_CERT_FILE", "CODEX_HOME"}
DEFAULT_ENV = {"PATH", "LANG", "LC_ALL", "PYTHONPATH", "HOME", "USER", "TMP", "TEMP", "TMPDIR"}
ENV_ALLOWLIST = DEFAULT_ENV | NEEDED_ENV
PROMPT_IMPL = (
    "Create a file named slugify.py in the current directory. "
    "It must define a function slugify(text) that lowercases, "
    "replaces non-alphanumeric runs with a single hyphen, strips "
    "leading/trailing hyphens, and handles None and empty string. "
    "Write only that file. Do not ask questions."
)
PROMPT_TESTS = (
    "Create a directory tests and a file tests/test_slugify.py with "
    "exactly 3 pytest tests for slugify from slugify.py: basic, "
    "special characters, and empty/None. Write only that file."
)

CMD_IMPL = f"{CODEX} exec --skip-git-repo-check --sandbox danger-full-access {PROMPT_IMPL!r}"
CMD_TESTS = f"{CODEX} exec --skip-git-repo-check --sandbox danger-full-access {PROMPT_TESTS!r}"


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    if os.path.exists(WORK):
        shutil.rmtree(WORK)
    os.makedirs(WORK, exist_ok=True)
    os.chdir(WORK)

    print("[UNSANDBOXED] using codex CLI (network/login required)")

    db_url = f"sqlite:///{os.path.join(WORK, 'orch.db')}"
    cfg = OrchestratorConfig(database_url=db_url)
    orch = Orchestrator(config=cfg, database_url=db_url)

    print("env var NAMES passed to codex:")
    for k in sorted(n for n in ENV_ALLOWLIST if n in os.environ):
        print(f"  {k}")

    agent_a = ShellAgentAdapter(
        "agent_a",
        command_template=CMD_IMPL,
        sandboxed=False,
        working_dir=WORK,
        allowed_executables={CODEX},
        env_allowlist=ENV_ALLOWLIST,
        timeout=300,
    )
    orch.register_agent(agent_a, priority=10, permissions={Permission.TERMINAL_EXECUTE, Permission.FILE_WRITE})

    agent_b = ShellAgentAdapter(
        "agent_b",
        command_template=CMD_TESTS,
        sandboxed=False,
        working_dir=WORK,
        allowed_executables={CODEX},
        env_allowlist=ENV_ALLOWLIST,
        timeout=300,
    )
    orch.register_agent(agent_b, priority=10, permissions={Permission.TERMINAL_EXECUTE, Permission.FILE_WRITE})

    project = orch.create_project("slugify-ai", "Write slugify with tests via AI CLI")
    print(f"project: {project.id}")

    t1 = orch.create_task(project.id, TaskSpec(title="Implement slugify", description=PROMPT_IMPL, required_capabilities={"code_generation"}, review_required=True))
    orch.assign_task(t1.id, "agent_a")
    t2 = orch.create_task(project.id, TaskSpec(title="Write tests", description=PROMPT_TESTS, required_capabilities={"code_generation"}, dependencies=[t1.id], review_required=False))
    orch.assign_task(t2.id, "agent_b")
    t3 = orch.create_task(project.id, TaskSpec(title="Review", description="Review slugify", required_capabilities={"code_generation"}, dependencies=[t2.id], review_required=False))
    orch.assign_task(t3.id, "agent_b")

    # before hash
    impl_path = os.path.join(WORK, "slugify.py")
    before_hash = sha256_file(impl_path) if os.path.exists(impl_path) else "MISSING"
    print(f"slugify.py before hash: {before_hash}")

    ex1 = asyncio.run(orch.run_task(t1.id))
    print(f"implement: {ex1.status.value}")
    print("--- raw agent A output ---")
    print(ex1.output)
    print("--- end raw output ---")

    after_hash = sha256_file(impl_path) if os.path.exists(impl_path) else "MISSING"
    print(f"slugify.py after hash: {after_hash}")
    if os.path.exists(impl_path):
        print("--- slugify.py content ---")
        print(open(impl_path).read())
        print("--- end content ---")
    tests_path = os.path.join(WORK, "tests", "test_slugify.py")
    if os.path.exists(tests_path):
        print("--- tests/test_slugify.py content ---")
        print(open(tests_path).read())
        print("--- end tests content ---")

    ex2 = asyncio.run(orch.run_task(t2.id))
    print(f"tests: {ex2.status.value}")
    print("--- raw agent B output ---")
    print(ex2.output)
    print("--- end raw output ---")

    ex3 = asyncio.run(orch.run_task(t3.id))
    print(f"review: {ex3.status.value}")
    print("--- raw agent B (review) output ---")
    print(ex3.output)
    print("--- end raw review output ---")

    if before_hash != after_hash:
        print("PROOF: file changed (hash differs) -> code came from agent")
    else:
        print("WARNING: file hash unchanged")

    orch.submit_review(t1.id, "agent_b", "approved")
    v = orch.verify_project(project.id)
    print(f"verify_project: {v}")

    import subprocess
    r = subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=WORK, capture_output=True, text=True)
    print(r.stdout)
    if r.stderr:
        print(r.stderr)
    print(f"pytest returncode: {r.returncode}")

    # restart recover
    cfg2 = OrchestratorConfig(database_url=db_url)
    orch2 = Orchestrator(config=cfg2, database_url=db_url)
    tasks2 = orch2.list_tasks(project.id)
    print(f"recovered tasks: {len(tasks2)}")
    for t in tasks2:
        print(f"  {t.id}: {t.status.value}")

    return 0 if (ex1.status.value == "succeeded" and ex2.status.value == "succeeded" and r.returncode == 0) else 1


if __name__ == "__main__":
    raise SystemExit(main())
PY