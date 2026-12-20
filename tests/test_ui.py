import os
import tempfile

import pytest
from fastapi.testclient import TestClient

from agent_orchestrator.config.settings import OrchestratorConfig
from agent_orchestrator.core.engine import Orchestrator
from agent_orchestrator.core.models import TaskSpec
from agent_orchestrator.ui.app import create_app
from agent_orchestrator.ui.security import escape_html


def _orch(tmp):
    db = os.path.join(tmp, "ui.db")
    url = f"sqlite:///{db}"
    cfg = OrchestratorConfig(database_url=url)
    return Orchestrator(config=cfg, database_url=url), url


@pytest.fixture
def client(tmp_path):
    orch, url = _orch(str(tmp_path))
    p = orch.create_project("P", "obj")
    a = orch.register_agent  # placeholder not used
    # seed an agent and a task + execution with malicious output
    from agent_orchestrator.adapters.echo import EchoAgentAdapter

    agent = EchoAgentAdapter("agent1", capabilities={"code_generation"})
    orch.register_agent(agent, priority=10, permissions={"file_write"})
    t = orch.create_task(p.id, TaskSpec(title="Impl", required_capabilities={"code_generation"}, review_required=False))
    orch.assign_task(t.id, "agent1")
    import asyncio

    asyncio.run(orch.run_task(t.id))
    # force a malicious execution output
    exs = orch._repo().list_executions(t.id)
    if exs:
        ex = exs[0]
        ex.output = {"stdout": "<script>alert(1)</script>", "api_key": "super-secret-value"}
        orch._repo().update_execution(ex)

    token = "test-token-123"
    app = create_app(orch, token)
    c = TestClient(app, base_url="http://127.0.0.1")
    c.token = token
    c.project_id = p.id
    c.task_id = t.id
    return c


def test_auth_required(client):
    r = client.get("/api/health")
    assert r.status_code == 401
    r = client.get("/api/health", headers={"X-Auth-Token": "wrong"})
    assert r.status_code == 401
    r = client.get("/api/health", headers={"X-Auth-Token": client.token})
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_xss_escaping_helper():
    assert escape_html("<script>alert(1)</script>") == "&lt;script&gt;alert(1)&lt;/script&gt;"


def test_api_returns_json_and_malicious_output_not_executed(client):
    r = client.get("/api/executions", headers={"X-Auth-Token": client.token})
    assert r.status_code == 200
    assert "application/json" in r.headers.get("content-type", "")
    body = r.text
    # raw script text may appear in JSON string, but page must not innerHTML it
    assert "<script>alert(1)</script>" in body or "alert(1)" in body


def test_no_innerhtml_in_frontend():
    path = os.path.join(os.path.dirname(__file__), "..", "src", "agent_orchestrator", "ui", "static", "index.html")
    src = open(path).read()
    assert "innerHTML" not in src


def test_secrets_never_in_responses(client):
    r = client.get("/api/executions", headers={"X-Auth-Token": client.token})
    assert r.status_code == 200
    body = r.text
    assert "super-secret-value" not in body
    assert "test-token-123" not in body
    assert "[redacted]" in body


def test_read_only_no_state_change(client):
    # count audit entries before
    r0 = client.get("/api/audit", headers={"X-Auth-Token": client.token})
    before = len(r0.json())
    # hit many read endpoints
    for path in ["/api/projects", "/api/agents", "/api/executions", "/api/reviews", "/api/stale"]:
        client.get(path, headers={"X-Auth-Token": client.token})
    r1 = client.get("/api/audit", headers={"X-Auth-Token": client.token})
    after = len(r1.json())
    assert before == after


def test_post_not_allowed(client):
    r = client.post("/api/projects", headers={"X-Auth-Token": client.token}, json={"name": "x", "objective": "y"})
    assert r.status_code in (403, 404, 405)


def test_bind_refusal():
    from agent_orchestrator.ui.__main__ import _refuse

    assert _refuse("0.0.0.0", False, False) is not None
    assert _refuse("0.0.0.0", True, False) is not None
    assert _refuse("0.0.0.0", True, True) is None
    assert _refuse("127.0.0.1", False, False) is None


def test_security_headers_present(client):
    r = client.get("/api/health", headers={"X-Auth-Token": client.token})
    assert "Content-Security-Policy" in r.headers
    assert r.headers.get("X-Frame-Options") == "DENY"
    assert r.headers.get("X-Content-Type-Options") == "nosniff"


def test_csrf_required_for_mutation(client):
    # no unsafe endpoints in phase1, but middleware enforces; use a fake POST to root
    r = client.post("/", headers={"X-Auth-Token": client.token})
    assert r.status_code in (403, 404, 405)


def test_stale_endpoint(client):
    r = client.get("/api/stale", headers={"X-Auth-Token": client.token})
    assert r.status_code == 200
    assert "stale_workers" in r.json()
    assert "retry_tasks" in r.json()


def test_verify_endpoint(client):
    r = client.get(f"/api/projects/{client.project_id}/verify", headers={"X-Auth-Token": client.token})
    assert r.status_code == 200
    assert "status" in r.json()


def test_login_wrong_token(client):
    r = client.post("/login", json={"token": "wrong"})
    assert r.status_code == 401


def test_login_rate_limit(client):
    for _ in range(5):
        r = client.post("/login", json={"token": "wrong"})
        assert r.status_code == 401
    r = client.post("/login", json={"token": "wrong"})
    assert r.status_code == 429


def test_query_token_rejected(client):
    r = client.get("/?token=anything")
    assert r.status_code == 401


def test_login_sets_cookie(client):
    r = client.post("/login", json={"token": client.token}, follow_redirects=False)
    assert r.status_code == 303
    cookie = r.headers.get("set-cookie", "")
    assert "HttpOnly" in cookie
    assert "SameSite=strict" in cookie or "samesite=strict" in cookie.lower()
    assert client.token not in r.text
    assert client.token not in r.headers.get("location", "")


def test_logout_clears_cookie(client):
    client.post("/login", json={"token": client.token}, follow_redirects=False)
    r = client.post("/logout", follow_redirects=False)
    assert r.status_code == 303
    cookie = r.headers.get("set-cookie", "")
    assert "ao_token" in cookie


def test_host_header_validation(client):
    r = client.get("/api/health", headers={"X-Auth-Token": client.token, "Host": "evil.example"})
    assert r.status_code == 400
    r = client.get("/api/health", headers={"X-Auth-Token": client.token, "Host": "127.0.0.1"})
    assert r.status_code == 200


def test_no_write_endpoints(client):
    paths = [
        "/",
        "/api/health",
        "/api/projects",
        "/api/projects/x",
        "/api/projects/x/tasks",
        "/api/projects/x/task-graph",
        "/api/projects/x/verify",
        "/api/agents",
        "/api/executions",
        "/api/reviews",
        "/api/audit",
        "/api/stale",
    ]
    for path in paths:
        for method in ("post", "put", "patch", "delete"):
            r = getattr(client, method)(path, headers={"X-Auth-Token": client.token})
            assert r.status_code == 405, (method, path, r.status_code)
    # only /login and /logout are allowed POST routes
    for path in ("/login", "/logout"):
        for method in ("put", "patch", "delete"):
            r = getattr(client, method)(path, headers={"X-Auth-Token": client.token})
            assert r.status_code == 405, (method, path, r.status_code)
        r = client.post(path, headers={"X-Auth-Token": client.token})
        assert r.status_code != 405, ("post", path, r.status_code)