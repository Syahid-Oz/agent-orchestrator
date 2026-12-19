"""Shared helpers for the real_run_* scenario scripts."""
from __future__ import annotations

import base64
import http.server
import json
import os
import shutil
import socketserver
import subprocess
import sys
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

IMPL_CODE = '''def slugify(text):
    if text is None:
        return ""
    text = str(text)
    import unicodedata, re
    text = unicodedata.normalize("NFKD", text)
    text = text.encode("ascii", "ignore").decode("ascii")
    text = text.lower()
    text = re.sub(r"[^a-z0-9]+", "-", text)
    text = text.strip("-")
    text = re.sub(r"-+", "-", text)
    return text
'''

TEST_CODE = '''from slugify import slugify


def test_basic():
    assert slugify("Hello World") == "hello-world"


def test_special_chars():
    assert slugify("Hello, World!") == "hello-world"


def test_empty():
    assert slugify("") == ""
    assert slugify(None) == ""
'''

IMPL_B64 = base64.b64encode(IMPL_CODE.encode()).decode()
TEST_B64 = base64.b64encode(TEST_CODE.encode()).decode()

IMPL_CMD = (
    "python -c \"import base64\n"
    "open('slugify.py','wb').write(base64.b64decode('" + IMPL_B64 + "'))\""
)
TEST_CMD = (
    "python -c \"import os, base64\n"
    "os.makedirs('tests', exist_ok=True)\n"
    "open('tests/test_slugify.py','wb').write(base64.b64decode('" + TEST_B64 + "'))\""
)


class MockHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length) if length else b""
        text = body.decode("utf-8", errors="replace").lower()
        if "test" in text:
            payload = {"choices": [{"message": {"content": TEST_CODE}}], "usage": {"total_tokens": 10}}
        elif "review" in text:
            payload = {"choices": [{"message": {"content": "REVIEW: approved"}}], "usage": {"total_tokens": 5}}
        else:
            payload = {"choices": [{"message": {"content": IMPL_CODE}}], "usage": {"total_tokens": 7}}
        data = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def http_setup():
    """Return (base_url, env_var, is_mock, httpd_or_None)."""
    base = os.environ.get("ORCH_HTTP_BASE_URL")
    if base and os.environ.get("ORCH_HTTP_API_KEY"):
        return base, "ORCH_HTTP_API_KEY", False, None
    httpd = socketserver.ThreadingTCPServer(("127.0.0.1", 0), MockHandler)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    os.environ.setdefault("ORCH_TEST_API_KEY", "mock-secret-not-printed")
    return f"http://127.0.0.1:{port}", "ORCH_TEST_API_KEY", True, httpd


def make_cli_agent(agent_id, command, work):
    from agent_orchestrator.adapters.shell import ShellAgentAdapter
    return ShellAgentAdapter(
        agent_id,
        command_template=command,
        sandboxed=True,
        working_dir=work,
        allowed_executables={"python"},
        timeout=60,
    )


def make_http_agent(agent_id, base_url, env_var, is_mock):
    from agent_orchestrator.adapters.http import HttpAgentAdapter
    return HttpAgentAdapter(
        agent_id,
        base_url=base_url,
        auth_env_var=env_var,
        model="mock-model" if is_mock else "remote-model",
        allow_private_targets=is_mock,
        max_retries=0,
        timeout=30,
    )


def run_scenario(scenario_name, agent_a_kind, agent_b_kind):
    from agent_orchestrator.config.settings import OrchestratorConfig
    from agent_orchestrator.core.engine import Orchestrator
    from agent_orchestrator.core.models import TaskSpec
    from agent_orchestrator.security.permissions import Permission

    work = os.path.join(ROOT, f"real_run_{scenario_name}_work")
    if os.path.exists(work):
        shutil.rmtree(work)
    os.makedirs(work, exist_ok=True)

    base_url, env_var, is_mock, httpd = http_setup()
    mock = is_mock

    def L(msg):
        prefix = "[MOCK]" if mock else "[REAL]"
        print(f"{prefix} {msg}")

    L(f"scenario={scenario_name} agent_a={agent_a_kind} agent_b={agent_b_kind}")

    db_url = f"sqlite:///{os.path.join(work, 'orch.db')}"
    cfg = OrchestratorConfig(database_url=db_url)
    orch = Orchestrator(config=cfg, database_url=db_url)

    # register agents
    if agent_a_kind == "cli":
        agent_a = make_cli_agent("agent_a", IMPL_CMD, work)
        orch.register_agent(agent_a, priority=10, permissions={Permission.TERMINAL_EXECUTE, Permission.FILE_READ, Permission.FILE_WRITE})
    else:
        agent_a = make_http_agent("agent_a", base_url, env_var, mock)
        orch.register_agent(agent_a, priority=10, permissions={Permission.NETWORK})
    if agent_b_kind == "cli":
        agent_b = make_cli_agent("agent_b", TEST_CMD, work)
        orch.register_agent(agent_b, priority=10, permissions={Permission.TERMINAL_EXECUTE, Permission.FILE_READ, Permission.FILE_WRITE})
    else:
        agent_b = make_http_agent("agent_b", base_url, env_var, mock)
        orch.register_agent(agent_b, priority=10, permissions={Permission.NETWORK})

    project = orch.create_project(f"{scenario_name}-project", "Write slugify(text) with 3 pytest tests")
    L(f"project created: {project.id}")

    t1 = orch.create_task(project.id, TaskSpec(title="Implement slugify", description="Implement slugify(text)", required_capabilities={"code_generation"}, review_required=True))
    orch.assign_task(t1.id, "agent_a")
    L("task1 (implement) assigned to agent_a")

    t2 = orch.create_task(project.id, TaskSpec(title="Write tests", description="Write 3 pytest tests for slugify", required_capabilities={"code_generation"}, dependencies=[t1.id], review_required=False))
    orch.assign_task(t2.id, "agent_b")
    L("task2 (tests) assigned to agent_b")

    t3 = orch.create_task(project.id, TaskSpec(title="Review implementation", description="Review slugify implementation and tests", required_capabilities={"code_generation"}, dependencies=[t2.id], review_required=False))
    orch.assign_task(t3.id, "agent_b")
    L("task3 (review) assigned to agent_b")

    import asyncio

    steps = []

    def record(label, ok, detail=""):
        steps.append((label, ok))
        L(f"{label}: {'PASS' if ok else 'FAIL'} {detail}".rstrip())

    # implement
    try:
        ex1 = asyncio.run(orch.run_task(t1.id))
        if ex1.status.value != "succeeded":
            raise RuntimeError(ex1.error)
        if agent_a_kind in ("http", "api"):
            text = ex1.output.get("response", "") if isinstance(ex1.output, dict) else ""
            with open(os.path.join(work, "slugify.py"), "w", encoding="utf-8") as f:
                f.write(text)
        record("implement", True)
    except Exception as e:
        record("implement", False, str(e))

    # tests
    try:
        ex2 = asyncio.run(orch.run_task(t2.id))
        if ex2.status.value != "succeeded":
            raise RuntimeError(ex2.error)
        if agent_b_kind in ("http", "api"):
            text = ex2.output.get("response", "") if isinstance(ex2.output, dict) else ""
            os.makedirs(os.path.join(work, "tests"), exist_ok=True)
            with open(os.path.join(work, "tests", "test_slugify.py"), "w", encoding="utf-8") as f:
                f.write(text)
        record("write_tests", True)
    except Exception as e:
        record("write_tests", False, str(e))

    # review
    try:
        ex3 = asyncio.run(orch.run_task(t3.id))
        if ex3.status.value != "succeeded":
            raise RuntimeError(ex3.error)
        orch.submit_review(t1.id, "agent_b", "approved")
        record("review", True)
    except Exception as e:
        record("review", False, str(e))

    # verify project
    try:
        v = orch.verify_project(project.id)
        if v.get("status") != "complete":
            raise RuntimeError(str(v.get("issues")))
        record("verify_project", True)
    except Exception as e:
        record("verify_project", False, str(e))

    # pytest
    try:
        r = subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=work, capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(r.stdout + r.stderr)
        record("pytest", True)
    except Exception as e:
        record("pytest", False, str(e)[:200])

    # restart + recover
    try:
        cfg2 = OrchestratorConfig(database_url=db_url)
        orch2 = Orchestrator(config=cfg2, database_url=db_url)
        tasks2 = orch2.list_tasks(project.id)
        if len(tasks2) != 3 or not all(t.status.value == "completed" for t in tasks2):
            raise RuntimeError("state not recovered")
        record("restart_recover", True)
    except Exception as e:
        record("restart_recover", False, str(e))

    # messages (already used send_message? send one)
    try:
        orch.send_message(project.id, "orchestrator", {"action": "run_complete"}, recipient_id="user")
        record("messages", True)
    except Exception as e:
        record("messages", False, str(e))

    if httpd is not None:
        httpd.shutdown()

    # summary table
    print("\n--- summary ---")
    print(f"{'step':<20}{'result':<8}")
    for label, ok in steps:
        print(f"{label:<20}{'PASS' if ok else 'FAIL':<8}")
    all_ok = all(ok for _, ok in steps)
    print(f"overall: {'PASS' if all_ok else 'FAIL'}")

    # cleanup
    shutil.rmtree(work, ignore_errors=True)

    return 0 if all_ok else 1

