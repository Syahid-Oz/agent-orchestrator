"""HTTP agent adapter: calls a remote HTTP endpoint (provider-agnostic)."""
from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import socket
import ssl
import time
import urllib.parse
from http.client import HTTPConnection, HTTPSConnection
from typing import Any, Dict, Optional, Set

from ..core.enums import ExecutionStatus
from ..core.models import Task
from .base import AgentAdapter
from ..security.permissions import Permission


_PRIVATE_NETWORKS = [
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("::1/128"),
]

MAX_RESPONSE_BYTES = 1_000_000


def _is_private_ip(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return True
    return any(addr in net for net in _PRIVATE_NETWORKS)


def _redact(text: str, secret: Optional[str]) -> str:
    if secret and secret in text:
        return text.replace(secret, "[REDACTED]")
    return text


def _get_nested(obj: Any, path: str) -> Any:
    cur = obj
    for part in path.split("."):
        if isinstance(cur, dict):
            if part in cur:
                cur = cur[part]
            else:
                try:
                    cur = cur[int(part)]
                except (ValueError, KeyError, TypeError, IndexError):
                    return None
        elif isinstance(cur, list):
            try:
                cur = cur[int(part)]
            except (ValueError, IndexError):
                return None
        else:
            return None
    return cur


class HttpAgentAdapter(AgentAdapter):
    required_permissions = {Permission.NETWORK}

    def __init__(
        self,
        agent_id: str,
        name: str = "HTTP Agent",
        base_url: str = "",
        auth_env_var: Optional[str] = None,
        auth_scheme: str = "Bearer",
        endpoint_path: str = "/chat/completions",
        model: str = "",
        capabilities: Optional[Set[str]] = None,
        timeout: int = 30,
        max_retries: int = 0,
        allowed_hosts: Optional[Set[str]] = None,
        allow_private_targets: bool = False,
        response_text_path: str = "choices.0.message.content",
    ):
        super().__init__(agent_id, name, provider="http", model=model)
        self._caps = capabilities or {"code_generation"}
        self.base_url = base_url.rstrip("/")
        self.auth_env_var = auth_env_var
        self.auth_scheme = auth_scheme
        self.endpoint_path = endpoint_path
        self.timeout = timeout
        self.max_retries = max_retries
        parsed = urllib.parse.urlsplit(self.base_url)
        self._base_host = parsed.hostname or ""
        self._base_scheme = parsed.scheme
        self._base_port = parsed.port
        if allowed_hosts is None:
            allowed_hosts = {self._base_host} if self._base_host else set()
        self.allowed_hosts = set(allowed_hosts)
        self.allow_private_targets = allow_private_targets
        self.response_text_path = response_text_path
        self._executions: Dict[str, Dict[str, Any]] = {}

    @property
    def capabilities(self) -> Set[str]:
        return set(self._caps)

    def _secret(self) -> Optional[str]:
        if not self.auth_env_var:
            return None
        return os.environ.get(self.auth_env_var)

    def _validate_target(self, host: str, scheme: str) -> None:
        if not host:
            raise ValueError("missing host")
        if host not in self.allowed_hosts:
            raise ValueError(f"host not allowed: {host}")
        if scheme not in ("http", "https"):
            raise ValueError(f"unsupported scheme: {scheme}")
        if not self.allow_private_targets and scheme != "https":
            raise ValueError("https required")

    def _do_request(self, method: str, url: str, body: Optional[bytes], secret: Optional[str]) -> Dict[str, Any]:
        parsed = urllib.parse.urlsplit(url)
        scheme = parsed.scheme
        host = parsed.hostname or ""
        port = parsed.port
        path = parsed.path or "/"
        if parsed.query:
            path = path + "?" + parsed.query

        self._validate_target(host, scheme)

        # resolve once and use this IP for the connection (stops DNS rebinding)
        try:
            infos = socket.getaddrinfo(host, None)
        except socket.gaierror as e:
            raise ValueError(f"dns resolution failed: {e}")
        if not infos:
            raise ValueError(f"dns resolution failed: {host}")
        ip = infos[0][4][0]
        if (not self.allow_private_targets) and _is_private_ip(ip):
            raise ValueError(f"private target blocked: {ip}")

        if port is None:
            port = 443 if scheme == "https" else 80

        if scheme == "https":
            ctx = ssl.create_default_context()
            conn = HTTPSConnection(ip, port, context=ctx, server_hostname=host, timeout=self.timeout)
        else:
            conn = HTTPConnection(ip, port, timeout=self.timeout)

        headers = {"Host": host, "Content-Type": "application/json", "Accept": "application/json"}
        if secret:
            headers["Authorization"] = f"{self.auth_scheme} {secret}".strip()

        try:
            conn.request(method, path, body=body, headers=headers)
            resp = conn.getresponse()
            status = resp.status
            if 300 <= status < 400:
                conn.close()
                raise ValueError("redirect not allowed")
            data = b""
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                data += chunk
                if len(data) > MAX_RESPONSE_BYTES:
                    conn.close()
                    raise ValueError("response too large")
            raw = data.decode("utf-8", errors="replace")
        finally:
            conn.close()

        if status >= 400:
            msg = _redact(f"http {status}: {raw[:200]}", secret)
            raise ValueError(msg)

        try:
            obj = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            raise ValueError("invalid json response")
        text = _get_nested(obj, self.response_text_path)
        if text is None:
            for key in ("response", "text", "output", "content"):
                if isinstance(obj, dict) and key in obj:
                    text = obj[key]
                    break
        if not isinstance(text, str):
            text = "" if text is None else str(text)
        usage = obj.get("usage", {}) if isinstance(obj, dict) else {}
        return {"status_code": status, "text": text, "usage": usage, "raw": obj}

    async def health_check(self) -> bool:
        if not self.base_url:
            return False
        secret = self._secret()
        try:
            url = f"{self.base_url}/health"
            await asyncio.to_thread(self._do_request, "GET", url, None, secret)
            return True
        except Exception:
            return False

    async def execute(self, task, context=None):
        import datetime

        ex = self._make_execution(task, self.agent_id)
        ex.status = ExecutionStatus.RUNNING
        ex.started_at = datetime.datetime.now(datetime.timezone.utc)
        self._executions[ex.id] = {"status": ex.status, "output": None, "error": None}

        if not self.base_url:
            ex.status = ExecutionStatus.FAILED
            ex.error = "base_url not configured"
            ex.completed_at = datetime.datetime.now(datetime.timezone.utc)
            self._executions[ex.id] = {"status": ex.status, "output": ex.output, "error": ex.error}
            return ex

        if self.auth_env_var:
            secret = self._secret()
            if not secret:
                ex.status = ExecutionStatus.FAILED
                ex.error = "missing auth env var"
                ex.completed_at = datetime.datetime.now(datetime.timezone.utc)
                self._executions[ex.id] = {"status": ex.status, "output": ex.output, "error": ex.error}
                return ex
        else:
            secret = None

        prompt = task.description or task.title
        body_obj = {"model": self.model, "messages": [{"role": "user", "content": prompt}]}
        body = json.dumps(body_obj).encode("utf-8")
        url = f"{self.base_url}{self.endpoint_path}"

        last_error = None
        attempts = self.max_retries + 1
        for attempt in range(attempts):
            try:
                result = await asyncio.to_thread(self._do_request, "POST", url, body, secret)
                text = result["text"]
                ex.status = ExecutionStatus.SUCCEEDED
                ex.output = {"response": text, "status_code": result["status_code"], "usage": result["usage"]}
                ex.usage = result["usage"] or {}
                last_error = None
                break
            except Exception as e:
                msg = _redact(str(e), secret)
                retryable = False
                if "http 502" in msg.lower() or "http 503" in msg.lower() or "http 504" in msg.lower():
                    retryable = True
                if isinstance(e, (ConnectionError, socket.timeout, TimeoutError, OSError)):
                    if "timed out" not in msg.lower() and "timeout" not in msg.lower():
                        retryable = True
                if "timed out" in msg.lower() or "timeout" in msg.lower():
                    retryable = False
                last_error = msg
                if retryable and attempt < attempts - 1:
                    await asyncio.sleep(2 ** attempt)
                    continue
                break

        if last_error is not None:
            ex.status = ExecutionStatus.FAILED
            ex.error = last_error

        ex.completed_at = datetime.datetime.now(datetime.timezone.utc)
        self._executions[ex.id] = {"status": ex.status, "output": ex.output, "error": ex.error}
        return ex

    async def get_status(self, execution_id):
        info = self._executions.get(execution_id, {})
        return info.get("status", ExecutionStatus.QUEUED)

    async def get_output(self, execution_id):
        info = self._executions.get(execution_id, {})
        return info.get("output")

    async def cancel(self, execution_id):
        info = self._executions.get(execution_id)
        if info:
            info["status"] = ExecutionStatus.CANCELLED
            return True
        return False

