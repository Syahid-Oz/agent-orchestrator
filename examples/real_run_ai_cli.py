"""Real AI run using the Codex CLI (unsandboxed, network/login required).

Run:
    python examples/real_run_ai_cli.py < /dev/null
"""
from __future__ import annotations

import asyncio
import hashlib
import os
import re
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
REVIEWER_CLI = os.environ.get("REVIEWER_CLI", "codex").strip().lower()
OLLAMA_MODEL = os.environ.get("OLLAMA_MODEL", "qwen3:4b-instruct")
OLLAMA_ENV = DEFAULT_ENV | {"OLLAMA_HOST", "OLLAMA_MODELS", "OLLAMA_KEEP_ALIVE", "OLLAMA_NUM_PARALLEL"}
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
# Required verdict format: "VERDICT: APPROVE" or "VERDICT: REJECT: <reason>"
PROMPT_REVIEW = (
    "Read the files slugify.py and tests/test_slugify.py in the current directory. "
    "Review whether slugify matches the tests and requirements: lowercases, "
    "replaces non-alphanumeric runs with a single hyphen, strips leading/trailing "
    "hyphens, handles None and empty string. "
    "Output exactly one line and nothing else: 'VERDICT: APPROVE' if correct, "
    "or 'VERDICT: REJECT: reason' if not. Do not write or modify files."
)

CMD_IMPL = f"{CODEX} exec --skip-git-repo-check --sandbox danger-full-access {PROMPT_IMPL!r}"
CMD_TESTS = f"{CODEX} exec --skip-git-repo-check --sandbox danger-full-access {PROMPT_TESTS!r}"
CMD_REVIEW = f"{CODEX} exec --skip-git-repo-check --sandbox danger-full-access {PROMPT_REVIEW!r}"

if REVIEWER_CLI == "codex":
    REVIEWER_CMD = CMD_REVIEW
    REVIEWER_ALLOWED = {CODEX}
    REVIEWER_ENV = ENV_ALLOWLIST
elif REVIEWER_CLI == "ollama":
    REVIEWER_CMD = "python ollama_review.py"
    REVIEWER_ALLOWED = {"python"}
    REVIEWER_ENV = OLLAMA_ENV
else:
    raise SystemExit(f"unsupported REVIEWER_CLI: {REVIEWER_CLI}")


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_verdict(output):
    if isinstance(output, dict):
        text = (output.get("stdout") or "") + "\n" + (output.get("stderr") or "")
    else:
        text = str(output)
    for line in text.splitlines():
        s = line.strip()
        if s.lower().startswith("verdict:"):
            rest = s[len("verdict:"):].strip()
            if rest.upper() == "APPROVE":
                return "approved", ""
            if rest.upper().startswith("REJECT"):
                reason = rest[6:].strip()
                if reason.startswith(":"):
                    reason = reason[1:].strip()
                return "rejected", reason
    return None, ""


def main():
    if os.path.exists(WORK):
        shutil.rmtree(WORK)
    os.makedirs(WORK, exist_ok=True)
    if REVIEWER_CLI == "ollama":
        helper = os.path.join(WORK, "ollama_review.py")
        with open(helper, "w", encoding="utf-8") as f:
            f.write("import subprocess, sys\n")
            f.write("code = open('slugify.py').read()\n")
            f.write("tests = open('tests/test_slugify.py').read()\n")
            f.write("prompt = 'Review the following files.\\n--- slugify.py ---\\n' + code + '\\n--- tests/test_slugify.py ---\\n' + tests + '\\nOutput exactly one line and nothing else: VERDICT: APPROVE or VERDICT: REJECT: reason.\\n'\n")
            f.write("r = subprocess.run(['ollama', 'run', '" + OLLAMA_MODEL + "'], input=prompt, capture_output=True, text=True, timeout=280)\n")
            f.write("sys.stdout.write(r.stdout)\n")
            f.write("sys.stderr.write(r.stderr)\n")
            f.write("sys.exit(r.returncode)\n")
    os.chdir(WORK)

    print("[UNSANDBOXED] using codex CLI (network/login required)")

    db_url = f"sqlite:///{os.path.join(WORK, 'orch.db')}"
    cfg = OrchestratorConfig(database_url=db_url)
    orch = Orchestrator(config=cfg, database_url=db_url)

    print("env var NAMES passed to author (codex):")
    for k in sorted(n for n in ENV_ALLOWLIST if n in os.environ):
        print(f"  {k}")
    print(f"reviewer CLI: {REVIEWER_CLI}")
    print("env var NAMES passed to reviewer:")
    for k in sorted(n for n in REVIEWER_ENV if n in os.environ):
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

    agent_c = ShellAgentAdapter(
        "agent_c",
        command_template=REVIEWER_CMD,
        sandboxed=False,
        working_dir=WORK,
        allowed_executables=REVIEWER_ALLOWED,
        env_allowlist=REVIEWER_ENV,
        timeout=300,
    )
    orch.register_agent(agent_c, priority=10, permissions={Permission.TERMINAL_EXECUTE, Permission.FILE_READ})

    project = orch.create_project("slugify-ai", "Write slugify with tests via AI CLI")
    print(f"project: {project.id}")

    t1 = orch.create_task(project.id, TaskSpec(title="Implement slugify", description=PROMPT_IMPL, required_capabilities={"code_generation"}, review_required=True, metadata={"review_mode": "independent"}))
    orch.assign_task(t1.id, "agent_a")
    t2 = orch.create_task(project.id, TaskSpec(title="Write tests", description=PROMPT_TESTS, required_capabilities={"code_generation"}, dependencies=[t1.id], review_required=False))
    orch.assign_task(t2.id, "agent_b")
    t3 = orch.create_task(project.id, TaskSpec(title="Review", description=PROMPT_REVIEW, required_capabilities={"code_generation"}, dependencies=[t2.id], review_required=False))
    orch.assign_task(t3.id, "agent_c")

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
    print(f"review error: {ex3.error}")
    print("--- raw agent C (review) output ---")
    print(ex3.output)
    print("--- end raw review output ---")

    v_status, v_reason = parse_verdict(ex3.output)
    print(f"parsed verdict: {v_status} {v_reason}".strip())

    if before_hash != after_hash:
        print("PROOF: file changed (hash differs) -> code came from agent")
    else:
        print("WARNING: file hash unchanged")

    reviewer = "agent_c"
    author = "agent_a"
    assert reviewer != author, "reviewer must not be author"

    raw_review = ex3.output
    if isinstance(raw_review, dict):
        raw_review = (raw_review.get("stdout") or "") + "\n" + (raw_review.get("stderr") or "")

    if v_status == "approved":
        orch.submit_review(t1.id, reviewer, "approved", comments=str(raw_review or ""))
    else:
        orch.submit_review(t1.id, reviewer, "rejected", comments=str(v_reason or raw_review or ""))

    # pytest
    import subprocess
    r = subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=WORK, capture_output=True, text=True)
    print(r.stdout)
    if r.stderr:
        print(r.stderr)
    print(f"pytest returncode: {r.returncode}")

    orch.record_test_result(project.id, "pytest", passed=(r.returncode == 0), output=(r.stdout or "") + (r.stderr or ""), task_id=t2.id)

    v = orch.verify_project(project.id)
    print(f"verify_project: {v}")

    # restart recover
    cfg2 = OrchestratorConfig(database_url=db_url)
    orch2 = Orchestrator(config=cfg2, database_url=db_url)
    tasks2 = orch2.list_tasks(project.id)
    print(f"recovered tasks: {len(tasks2)}")
    for t in tasks2:
        print(f"  {t.id}: {t.status.value}")

    ok = (ex1.status.value == "succeeded" and ex2.status.value == "succeeded" and ex3.status.value == "succeeded"
          and v_status == "approved" and r.returncode == 0 and v.get("status") == "complete")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
