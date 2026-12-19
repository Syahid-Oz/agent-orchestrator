"""Small real task through the full orchestrator.

Run from the agent-orchestrator directory:
    python examples/real_run.py
"""
from __future__ import annotations

import asyncio
import base64
import http.server
import json
import os
import socketserver
import tempfile
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORK = os.path.join(ROOT, "real_run_work")

# --- implementation code written by the shell agent ---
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
IMPL_B64 = base64.b64encode(IMPL_CODE.encode()).decode()

# --- test code returned by the HTTP agent ---
TEST_CODE = '''from slugify import slugify


def test_basic():
    assert slugify("Hello World") == "hello-world"


def test_special_chars():
    assert slugify("Hello, World!") == "hello-world"


def test_empty():
    assert slugify("") == ""
    assert slugify(None) == ""
'''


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
            payload = {"choices": [{"message": {"content": "ok"}}], "usage": {"total_tokens": 1}}
        data = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def main():
    # clean work dir
    if os.path.exists(WORK):
        for f in os.listdir(WORK):
            p = os.path.join(WORK, f)
            if os.path.isfile(p):
                os.remove(p)
    os.makedirs(WORK, exist_ok=True)

    # mock HTTP server (no real API key available -> mock run)
    httpd = socketserver.ThreadingTCPServer(("127.0.0.1", 0), MockHandler)
    port = httpd.server_address[1]
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base_url = f"http://127.0.0.1:{port}"
    print(f"[mock] HTTP server on {base_url} (run labeled MOCK)")

    os.environ["ORCH_TEST_API_KEY"] = "mock-secret-not-printed"

    from agent_orchestrator.adapters.http import HttpAgentAdapter
    from agent_orchestrator.adapters.shell import ShellAgentAdapter
    from agent_orchestrator.config.settings import OrchestratorConfig
    from agent_orchestrator.core.engine import Orchestrator
    from agent_orchestrator.core.models import TaskSpec
    from agent_orchestrator.security.permissions import Permission

    db_url = f"sqlite:///{os.path.join(WORK, 'orch.db')}"
    cfg = OrchestratorConfig(database_url=db_url)
    orch = Orchestrator(config=cfg, database_url=db_url)

    # Agent A: shell, sandboxed
    cmd = f"python -c \"import base64\nopen('slugify.py','wb').write(base64.b64decode('{IMPL_B64}'))\""
    agent_a = ShellAgentAdapter(
        "agent_a",
        command_template=cmd,
        sandboxed=True,
        working_dir=WORK,
        allowed_executables={"python"},
        timeout=60,
    )
    orch.register_agent(agent_a, priority=10, permissions={Permission.TERMINAL_EXECUTE, Permission.FILE_READ, Permission.FILE_WRITE})

    # Agent B: http (mock)
    agent_b = HttpAgentAdapter(
        "agent_b",
        base_url=base_url,
        auth_env_var="ORCH_TEST_API_KEY",
        model="mock-model",
        allow_private_targets=True,
        max_retries=0,
        timeout=30,
    )
    orch.register_agent(agent_b, priority=10, permissions={Permission.NETWORK})

    project = orch.create_project("slugify-project", "Write slugify with tests")
    print(f"[1] project created: {project.id}")

    t1 = orch.create_task(project.id, TaskSpec(title="Implement slugify", description="Implement slugify(text)", required_capabilities={"code_generation"}, review_required=True))
    orch.assign_task(t1.id, "agent_a")
    print(f"[2] task1 (implement) assigned to agent_a")

    t2 = orch.create_task(project.id, TaskSpec(title="Write tests", description="Write 3 pytest tests for slugify", required_capabilities={"code_generation"}, dependencies=[t1.id], review_required=False))
    orch.assign_task(t2.id, "agent_b")
    print(f"[3] task2 (tests) assigned to agent_b")

    t3 = orch.create_task(project.id, TaskSpec(title="Review implementation", description="Review slugify implementation and tests", required_capabilities={"code_generation"}, dependencies=[t2.id], review_required=False))
    orch.assign_task(t3.id, "agent_b")
    print(f"[4] task3 (review) assigned to agent_b")

    # run in order
    ex1 = asyncio.run(orch.run_task(t1.id))
    print(f"[5] implement: {ex1.status.value}")
    assert ex1.status.value == "succeeded", ex1.error

    ex2 = asyncio.run(orch.run_task(t2.id))
    print(f"[6] tests: {ex2.status.value}")
    assert ex2.status.value == "succeeded", ex2.error
    # write test file from HTTP response
    resp_text = ""
    if isinstance(ex2.output, dict):
        resp_text = ex2.output.get("response", "")
    os.makedirs(os.path.join(WORK, "tests"), exist_ok=True)
    with open(os.path.join(WORK, "tests", "test_slugify.py"), "w") as f:
        f.write(resp_text)
    print("[7] wrote tests/test_slugify.py from HTTP response")

    ex3 = asyncio.run(orch.run_task(t3.id))
    print(f"[8] review: {ex3.status.value} -> {ex3.output}")
    orch.submit_review(t1.id, "agent_b", "approved")
    print("[8b] review submitted: approved")

    orch.send_message(project.id, "orchestrator", {"action": "run_complete"}, recipient_id="user")
    v = orch.verify_project(project.id)
    print(f"[9] verify_project: {v}")

    # run pytest on produced code
    import subprocess, sys
    r = subprocess.run([sys.executable, "-m", "pytest", "-q"], cwd=WORK, capture_output=True, text=True)
    print("[10] pytest output:")
    print(r.stdout)
    if r.stderr:
        print(r.stderr)
    print(f"pytest returncode: {r.returncode}")

    # restart service: new Orchestrator on same DB
    cfg2 = OrchestratorConfig(database_url=db_url)
    orch2 = Orchestrator(config=cfg2, database_url=db_url)
    projects = orch2.list_projects()
    tasks = orch2.list_tasks(project.id)
    print(f"[11] recovered: projects={len(projects)}, tasks={len(tasks)}")
    for t in tasks:
        print(f"     {t.id}: {t.status.value}")

    httpd.shutdown()


if __name__ == "__main__":
    main()

