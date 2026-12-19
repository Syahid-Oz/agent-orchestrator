import http.server
import json
import os
import socket
import socketserver
import threading
import time

import pytest

from agent_orchestrator.adapters.http import HttpAgentAdapter
from agent_orchestrator.core.enums import ExecutionStatus
from agent_orchestrator.core.models import Task


class MockHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def do_GET(self):
        if self.path.startswith("/health"):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"status":"ok"}')
        elif self.path.startswith("/redirect"):
            self.send_response(302)
            self.send_header("Location", "http://evil.example.com/steal")
            self.end_headers()
        elif self.path.startswith("/big"):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"x":"' + b"a" * (1_100_000) + b'"}')
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length) if length else b""
        if self.path.startswith("/chat/completions"):
            resp = {"choices": [{"message": {"content": "hello-from-mock"}}], "usage": {"total_tokens": 5}}
            data = json.dumps(resp).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        elif self.path.startswith("/slow"):
            time.sleep(5)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"choices":[{"message":{"content":"late"}}]}')
        elif self.path.startswith("/503"):
            self.send_response(503)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"error":"unavailable"}')
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture
def mock_server():
    httpd = socketserver.ThreadingTCPServer(("127.0.0.1", 0), MockHandler)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{port}"
    httpd.shutdown()
    httpd.server_close()


def _task():
    return Task(id="t1", project_id="p", title="hi", description="say hi")


def test_http_success(mock_server):
    os.environ["TEST_API_KEY"] = "secretvalue123"
    try:
        a = HttpAgentAdapter("h", base_url=mock_server, auth_env_var="TEST_API_KEY", model="m", allow_private_targets=True)
        import asyncio
        ex = asyncio.run(a.execute(_task(), {}))
        assert ex.status == ExecutionStatus.SUCCEEDED
        assert "hello-from-mock" in str(ex.output)
    finally:
        os.environ.pop("TEST_API_KEY", None)


def test_http_host_allowlist_blocks(mock_server):
    os.environ["TEST_API_KEY"] = "secretvalue123"
    try:
        a = HttpAgentAdapter("h", base_url=mock_server, auth_env_var="TEST_API_KEY", model="m", allow_private_targets=True, allowed_hosts={"example.com"})
        import asyncio
        ex = asyncio.run(a.execute(_task(), {}))
        assert ex.status == ExecutionStatus.FAILED
        assert "host not allowed" in (ex.error or "")
    finally:
        os.environ.pop("TEST_API_KEY", None)


def test_http_private_ip_blocked(monkeypatch):
    import socket
    os.environ["TEST_API_KEY"] = "secretvalue123"
    try:
        monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(None, None, None, None, ("127.0.0.1", 0))])
        a = HttpAgentAdapter("h", base_url="https://example.com", auth_env_var="TEST_API_KEY", model="m", allow_private_targets=False)
        # allowed_hosts default example.com; private check should raise
        try:
            a._do_request("GET", "https://example.com/x", None, "secretvalue123")
            assert False, "expected private target blocked"
        except ValueError as e:
            assert "private target blocked" in str(e)
    finally:
        os.environ.pop("TEST_API_KEY", None)


def test_http_redactor():
    from agent_orchestrator.adapters.http import _redact
    assert _redact("token secretvalue123 here", "secretvalue123") == "token [REDACTED] here"


def test_http_redirect_blocked(mock_server):
    os.environ["TEST_API_KEY"] = "secretvalue123"
    try:
        a = HttpAgentAdapter("h", base_url=mock_server, auth_env_var="TEST_API_KEY", model="m", allow_private_targets=True)
        try:
            a._do_request("GET", f"{mock_server}/redirect", None, "secretvalue123")
            assert False, "expected redirect error"
        except ValueError as e:
            assert "redirect not allowed" in str(e)
    finally:
        os.environ.pop("TEST_API_KEY", None)


def test_http_secret_redaction(mock_server, caplog):
    import logging
    caplog.set_level(logging.DEBUG)
    os.environ["TEST_API_KEY"] = "secretvalue123"
    try:
        a = HttpAgentAdapter("h", base_url=mock_server, auth_env_var="TEST_API_KEY", model="m", allow_private_targets=True, endpoint_path="/nope")
        import asyncio
        ex = asyncio.run(a.execute(_task(), {}))
        assert "secretvalue123" not in (ex.error or "")
        assert "secretvalue123" not in str(ex.output)
        for rec in caplog.records:
            assert "secretvalue123" not in rec.getMessage()
    finally:
        os.environ.pop("TEST_API_KEY", None)


def test_http_missing_env_var(mock_server):
    os.environ.pop("TEST_API_KEY", None)
    a = HttpAgentAdapter("h", base_url=mock_server, auth_env_var="TEST_API_KEY", model="m", allow_private_targets=True)
    import asyncio
    ex = asyncio.run(a.execute(_task(), {}))
    assert ex.status == ExecutionStatus.FAILED
    assert "missing auth env var" in (ex.error or "")


def test_http_response_cap(mock_server):
    os.environ["TEST_API_KEY"] = "secretvalue123"
    try:
        a = HttpAgentAdapter("h", base_url=mock_server, auth_env_var="TEST_API_KEY", model="m", allow_private_targets=True)
        try:
            a._do_request("GET", f"{mock_server}/big", None, "secretvalue123")
            assert False, "expected too large"
        except ValueError as e:
            assert "too large" in str(e)
    finally:
        os.environ.pop("TEST_API_KEY", None)


def test_http_retry_on_503(mock_server):
    os.environ["TEST_API_KEY"] = "secretvalue123"
    try:
        a = HttpAgentAdapter("h", base_url=mock_server, auth_env_var="TEST_API_KEY", model="m", allow_private_targets=True, endpoint_path="/503", max_retries=1)
        import asyncio
        ex = asyncio.run(a.execute(_task(), {}))
        assert ex.status == ExecutionStatus.FAILED
    finally:
        os.environ.pop("TEST_API_KEY", None)


def test_http_no_retry_on_timeout(mock_server):
    os.environ["TEST_API_KEY"] = "secretvalue123"
    try:
        a = HttpAgentAdapter("h", base_url=mock_server, auth_env_var="TEST_API_KEY", model="m", allow_private_targets=True, endpoint_path="/slow", timeout=1, max_retries=2)
        import asyncio
        start = time.time()
        ex = asyncio.run(a.execute(_task(), {}))
        elapsed = time.time() - start
        assert ex.status == ExecutionStatus.FAILED
        assert elapsed < 4
    finally:
        os.environ.pop("TEST_API_KEY", None)


def test_http_engine_permission_denied():
    import asyncio, tempfile
    from agent_orchestrator.core.engine import Orchestrator
    from agent_orchestrator.config.settings import OrchestratorConfig
    from agent_orchestrator.core.models import TaskSpec
    tmp = tempfile.mkdtemp()
    db = os.path.join(tmp, "t.db")
    url = f"sqlite:///{db}"
    cfg = OrchestratorConfig(database_url=url)
    orch = Orchestrator(config=cfg, database_url=url)
    a = HttpAgentAdapter("h", base_url="http://example.com", model="m", allow_private_targets=True)
    orch.register_agent(a, priority=10, permissions={"terminal_execute"})
    p = orch.create_project("P", "obj")
    t = orch.create_task(p.id, TaskSpec(title="T", required_capabilities={"code_generation"}))
    orch.assign_task(t.id, "h")
    try:
        asyncio.run(orch.run_task(t.id))
        assert False, "expected failure"
    except Exception as e:
        assert "permission" in str(e).lower() or "network" in str(e).lower()
