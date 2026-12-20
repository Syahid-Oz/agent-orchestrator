"""Real AI review run: deliberately broken slugify code, Codex reviewer (unsandboxed).

The implementation returns its input unchanged, so the 3 tests fail and the
reviewer must return VERDICT: REJECT. The task must NOT complete.

Run:
    python examples/real_run_bad_code.py < /dev/null
"""
from __future__ import annotations

import asyncio
import os
import re
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from agent_orchestrator.adapters.echo import EchoAgentAdapter
from agent_orchestrator.adapters.shell import ShellAgentAdapter
from agent_orchestrator.config.settings import OrchestratorConfig
from agent_orchestrator.core.engine import Orchestrator
from agent_orchestrator.core.models import TaskSpec
from agent_orchestrator.security.permissions import Permission

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORK = os.path.join(ROOT, "real_run_bad_code_work")

CODEX = "codex"
NEEDED_ENV = {"USERPROFILE", "HOME", "APPDATA", "LOCALAPPDATA", "SYSTEMROOT", "TEMP", "TMP", "PATH", "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "SSL_CERT_FILE", "CODEX_HOME"}
DEFAULT_ENV = {"PATH", "LANG", "LC_ALL", "PYTHONPATH", "HOME", "USER", "TMP", "TEMP", "TMPDIR"}
ENV_ALLOWLIST = DEFAULT_ENV | NEEDED_ENV

BROKEN_CODE = "def slugify(text):\n    return text\n"

TEST_CODE = """from slugify import slugify


def test_basic():
    assert slugify("Hello World") == "hello-world"


def test_special_chars():
    assert slugify("Hello, World!") == "hello-world"


def test_empty():
    assert slugify("") == ""
    assert slugify(None) == ""
"""

PROMPT_REVIEW = (
    "Read the files slugify.py and tests/test_slugify.py in the current directory. "
    "Review whether slugify matches the tests and requirements: lowercases, "
    "replaces non-alphanumeric runs with a single hyphen, strips leading/trailing "
    "hyphens, handles None and empty string. "
    "Output exactly one line and nothing else: 'VERDICT: APPROVE' if correct, "
    "or 'VERDICT: REJECT: reason' if not. Do not write or modify files."
)

CMD_REVIEW = f"{CODEX} exec --skip-git-repo-check --sandbox danger-full-access {PROMPT_REVIEW!r}"


def parse_verdict(output):
    if isinstance(output, dict):
        text = (output.get("response") or "") + "\n" + (output.get("stdout") or "") + "\n" + (output.get("stderr") or "")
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


def codex_available():
    try:
        r = subprocess.run([CODEX, "--version"], capture_output=True, text=True, timeout=15)
        if r.returncode != 0:
            return False, (r.stderr or r.stdout or "").strip()
        r2 = subprocess.run([CODEX, "login", "status"], capture_output=True, text=True, timeout=15)
        if r2.returncode != 0:
            return False, (r2.stderr or r2.stdout or "").strip()
        out = (r2.stdout or "") + (r2.stderr or "")
        if "logged in" not in out.lower():
            return False, out.strip()
        return True, ""
    except Exception as e:
        return False, str(e)


def skip(msg):
    print(f"[SKIP] {msg}")
    print("Codex quota or login unavailable; skipping real run.")
    return 0


def main():
    ok, reason = codex_available()
    if not ok:
        return skip(reason or "codex not available")

    if os.path.exists(WORK):
        shutil.rmtree(WORK)
    os.makedirs(WORK, exist_ok=True)
    os.makedirs(os.path.join(WORK, "tests"), exist_ok=True)
    with open(os.path.join(WORK, "slugify.py"), "w", encoding="utf-8") as f:
        f.write(BROKEN_CODE)
    with open(os.path.join(WORK, "tests", "test_slugify.py"), "w", encoding="utf-8") as f:
        f.write(TEST_CODE)

    print("[UNSANDBOXED] using codex CLI (network/login required)")

    db_url = f"sqlite:///{os.path.join(WORK, 'orch.db')}"
    cfg = OrchestratorConfig(database_url=db_url)
    orch = Orchestrator(config=cfg, database_url=db_url)

    print("env var NAMES passed to codex:")
    for k in sorted(n for n in ENV_ALLOWLIST if n in os.environ):
        print(f"  {k}")

    # author agent: echo (no AI needed); files already written as broken code
    agent_a = EchoAgentAdapter("agent_a", capabilities={"code_generation"})
    orch.register_agent(agent_a, priority=10, permissions={Permission.FILE_WRITE})

    agent_c = ShellAgentAdapter(
        "agent_c",
        command_template=CMD_REVIEW,
        sandboxed=False,
        working_dir=WORK,
        allowed_executables={CODEX},
        env_allowlist=ENV_ALLOWLIST,
        timeout=300,
    )
    orch.register_agent(agent_c, priority=10, permissions={Permission.TERMINAL_EXECUTE, Permission.FILE_READ})

    project = orch.create_project("slugify-bad-code", "Review deliberately broken slugify")
    print(f"project: {project.id}")

    t1 = orch.create_task(project.id, TaskSpec(title="Implement slugify", description="Implement slugify(text)", required_capabilities={"code_generation"}, review_required=True, metadata={"review_mode": "independent"}))
    orch.assign_task(t1.id, "agent_a")

    ex1 = asyncio.run(orch.run_task(t1.id))
    print(f"implement: {ex1.status.value}")
    assert orch.get_task(t1.id).status.value == "in_review", orch.get_task(t1.id).status.value

    t3 = orch.create_task(project.id, TaskSpec(title="Review", description=PROMPT_REVIEW, required_capabilities={"code_generation"}, review_required=False))
    orch.assign_task(t3.id, "agent_c")

    ex3 = asyncio.run(orch.run_task(t3.id))
    print(f"review task: {ex3.status.value}")
    print(f"review error: {ex3.error}")
    print("--- raw agent C (review) output ---")
    print(ex3.output)
    print("--- end raw review output ---")

    raw_review = ex3.output
    if isinstance(raw_review, dict):
        raw_review = (raw_review.get("stdout") or "") + "\n" + (raw_review.get("stderr") or "")
    raw_text = str(raw_review)

    v_status, v_reason = parse_verdict(ex3.output)
    print(f"parsed verdict: {v_status} {v_reason}".strip())

    # skip cleanly on quota/login problems
    low = raw_text.lower()
    skip_markers = ("usage limit", "hit your", "upgrade to plus", "quota", "not logged", "please log", "login required", "authentication", "unauthorized")
    if v_status is None and any(m in low for m in skip_markers):
        shutil.rmtree(WORK, ignore_errors=True)
        return skip("codex quota or login unavailable")

    reviewer = "agent_c"
    author = "agent_a"
    assert reviewer != author, "reviewer must not be author"

    if v_status == "approved":
        orch.submit_review(t1.id, reviewer, "approved", comments=str(raw_review or ""))
    else:
        orch.submit_review(t1.id, reviewer, "rejected", comments=str(v_reason or raw_review or ""))

    task_status = orch.get_task(t1.id).status.value
    print(f"task status after review: {task_status}")

    # pytest (expected to fail because code is broken)
    import subprocess as _sp
    r = _sp.run([sys.executable, "-m", "pytest", "-q"], cwd=WORK, capture_output=True, text=True)
    print(r.stdout)
    if r.stderr:
        print(r.stderr)
    print(f"pytest returncode: {r.returncode}")

    orch.record_test_result(project.id, "pytest", passed=(r.returncode == 0), output=(r.stdout or "") + (r.stderr or ""), task_id=t1.id)

    v = orch.verify_project(project.id)
    print(f"verify_project: {v}")

    ok = (v_status == "rejected" and task_status != "completed")
    print(f"RESULT: verdict={v_status} task_status={task_status} -> {'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
PY