"""FastAPI application for the local web UI."""

from __future__ import annotations

import secrets
import time
from pathlib import Path
from urllib.parse import urlparse
from typing import Any, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

from .auth import check_token, extract_token
from .security import _secret_env_values, redact, security_headers

STATIC_DIR = Path(__file__).parent / "static"
TEMPLATE = STATIC_DIR / "index.html"

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def create_app(orch, ui_token: str, csrf_token: Optional[str] = None, allow_remote: bool = False):
    if csrf_token is None:
        csrf_token = secrets.token_urlsafe(32)
    secrets_set = _secret_env_values({ui_token})

    # Simple in-memory rate limiter for /login (per client IP).
    _failures: dict[str, list[float]] = {}
    _lock = __import__("threading").Lock()

    def _rate_limited(ip: str) -> bool:
        now = time.time()
        with _lock:
            times = [t for t in _failures.get(ip, []) if now - t < 60]
            _failures[ip] = times
            return len(times) >= 5

    def _record_failure(ip: str) -> None:
        with _lock:
            _failures.setdefault(ip, []).append(time.time())

    def _origin_ok(request: Request) -> bool:
        origin = request.headers.get("origin")
        if not origin:
            return True
        try:
            ohost = (urlparse(origin).hostname or "").lower()
        except Exception:
            return False
        host = (request.headers.get("host") or "").split(":")[0].strip().lower()
        return ohost == host

    app = FastAPI(title="agent-orchestrator ui", docs_url=None, redoc_url=None, openapi_url=None)

    def _dump(obj: Any) -> Any:
        if hasattr(obj, "model_dump"):
            return redact(obj.model_dump(mode="json"), secrets_set)
        if isinstance(obj, list):
            return [_dump(x) for x in obj]
        return redact(obj, secrets_set)

    @app.middleware("http")
    async def security_mw(request: Request, call_next):
        nonce = secrets.token_urlsafe(16)
        request.state.nonce = nonce
        headers = security_headers(nonce)
        # Host header validation
        if not allow_remote:
            host = (request.headers.get("host") or "").split(":")[0].strip().lower()
            if host not in {"127.0.0.1", "localhost", "[::1]", "::1"}:
                return JSONResponse({"detail": "invalid host"}, status_code=400, headers=headers)
        auth_exempt = request.url.path in ("/login", "/logout")
        authenticated = check_token(extract_token(request), ui_token)
        if not auth_exempt and not authenticated:
            if request.url.path == "/":
                return HTMLResponse(_login_page(nonce), status_code=401, headers=headers)
            return JSONResponse({"detail": "unauthorized"}, status_code=401, headers=headers)
        if request.method not in SAFE_METHODS:
            if request.url.path in ("/login", "/logout"):
                if not _origin_ok(request):
                    return JSONResponse({"detail": "csrf"}, status_code=403, headers=headers)
            else:
                route_methods = set()
                for route in app.routes:
                    if getattr(route, "path", None) == request.url.path:
                        route_methods |= getattr(route, "methods", set()) or set()
                if request.method in route_methods:
                    if request.headers.get("x-csrf-token") != csrf_token:
                        return JSONResponse({"detail": "csrf"}, status_code=403, headers=headers)
        response = await call_next(request)
        for key, value in headers.items():
            response.headers[key] = value
        # Set HttpOnly SameSite cookie on successful auth (not on logout)
        if authenticated and request.url.path != "/logout":
            response.set_cookie("ao_token", ui_token, httponly=True, samesite="strict", path="/")
        return response

    @app.get("/")
    async def index(request: Request):
        nonce = request.state.nonce
        template = TEMPLATE.read_text(encoding="utf-8")
        html = template.replace("{{NONCE}}", nonce).replace("{{CSRF}}", csrf_token)
        return HTMLResponse(html)

    @app.post("/login")
    async def login(request: Request):
        ip = request.client.host if request.client else "unknown"
        if _rate_limited(ip):
            return JSONResponse({"detail": "rate limited"}, status_code=429)
        content_type = request.headers.get("content-type", "")
        token = None
        if "application/json" in content_type:
            try:
                data = await request.json()
                token = (data or {}).get("token")
            except Exception:
                token = None
        else:
            try:
                form = await request.form()
                token = form.get("token")
            except Exception:
                token = None
        if not check_token(token, ui_token):
            _record_failure(ip)
            return JSONResponse({"detail": "unauthorized"}, status_code=401)
        resp = RedirectResponse(url="/", status_code=303)
        resp.set_cookie("ao_token", ui_token, httponly=True, samesite="strict", path="/")
        return resp

    @app.post("/logout")
    async def logout(request: Request):
        resp = RedirectResponse(url="/", status_code=303)
        resp.delete_cookie("ao_token", path="/")
        return resp

    @app.get("/api/health")
    async def health():
        return {"status": "ok"}

    @app.get("/api/projects")
    async def projects():
        return [_dump(p) for p in orch.list_projects()]

    @app.get("/api/projects/{project_id}")
    async def project(project_id: str):
        try:
            p = orch.get_project(project_id)
        except Exception as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        if p is None:
            raise HTTPException(status_code=404, detail="not found")
        return _dump(p)

    @app.get("/api/projects/{project_id}/tasks")
    async def tasks(project_id: str):
        try:
            items = orch.list_tasks(project_id)
        except Exception as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        return [_dump(t) for t in items]

    @app.get("/api/projects/{project_id}/task-graph")
    async def task_graph(project_id: str):
        try:
            items = orch.list_tasks(project_id)
        except Exception as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        nodes = []
        edges = []
        for t in items:
            status = t.status.value if hasattr(t.status, "value") else str(t.status)
            nodes.append({"id": t.id, "title": t.title, "status": status, "dependencies": list(t.dependencies)})
            for dep in t.dependencies:
                edges.append({"source": dep, "target": t.id})
        return redact({"nodes": nodes, "edges": edges}, secrets_set)

    @app.get("/api/projects/{project_id}/verify")
    async def verify(project_id: str):
        try:
            return redact(orch.verify_project(project_id), secrets_set)
        except Exception as exc:
            raise HTTPException(status_code=404, detail=str(exc))

    @app.get("/api/agents")
    async def agents():
        return [_dump(a) for a in orch.list_agents()]

    @app.get("/api/executions")
    async def executions(task_id: Optional[str] = None):
        repo = orch._repo()
        if task_id:
            items = repo.list_executions(task_id)
        else:
            items = []
            for p in orch.list_projects():
                for t in orch.list_tasks(p.id):
                    items.extend(repo.list_executions(t.id))
        return [_dump(e) for e in items]

    @app.get("/api/reviews")
    async def reviews(task_id: Optional[str] = None):
        return [_dump(r) for r in orch.list_reviews(task_id)]

    @app.get("/api/audit")
    async def audit(project_id: Optional[str] = None):
        try:
            return redact(orch._repo().list_audit(project_id), secrets_set)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.get("/api/stale")
    async def stale(project_id: Optional[str] = None):
        stale_workers = orch.heartbeats.stale_workers()
        if project_id:
            projects = [orch.get_project(project_id)]
        else:
            projects = orch.list_projects()
        projects = [p for p in projects if p is not None]
        retry_tasks = []
        for p in projects:
            for t in orch.list_tasks(p.id):
                if getattr(t, "attempts", 0):
                    retry_tasks.append(
                        {
                            "project_id": p.id,
                            "task_id": t.id,
                            "status": t.status.value if hasattr(t.status, "value") else str(t.status),
                            "attempts": t.attempts,
                            "max_attempts": t.max_attempts,
                        }
                    )
        return redact({"stale_workers": stale_workers, "retry_tasks": retry_tasks}, secrets_set)

    return app


def _login_page(nonce: str) -> str:
    return (
        "<!doctype html><html><head><meta charset='utf-8'>"
        f"<style nonce='{nonce}'>body{{font-family:sans-serif;margin:2rem}}</style></head>"
        "<body><h1>agent-orchestrator</h1>"
        "<form method='post' action='/login'>"
        "<label>Token <input type='password' name='token' required></label>"
        "<button type='submit'>Login</button></form></body></html>"
    )


def run(host: str, port: int, token: str, database_url: Optional[str] = None, allow_remote: bool = False):
    import uvicorn

    from ..config.settings import OrchestratorConfig
    from ..core.engine import Orchestrator

    cfg = OrchestratorConfig()
    if database_url:
        cfg.database_url = database_url
    db_url = database_url or cfg.database_url
    orch = Orchestrator(config=cfg, database_url=db_url)
    app = create_app(orch, token, allow_remote=allow_remote)
    uvicorn.run(app, host=host, port=port)