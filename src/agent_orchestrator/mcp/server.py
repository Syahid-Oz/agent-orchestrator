"""MCP server exposing orchestration functions."""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from mcp.server.fastmcp import FastMCP

from ..config.settings import OrchestratorConfig
from ..core.engine import Orchestrator
from ..security.mcp_auth import MCPAuthenticator
from ..core.enums import TaskStatus
from ..core.models import TaskSpec

mcp = FastMCP("agent-orchestrator")

_orch: Optional[Orchestrator] = None

_MCP_AUTH = MCPAuthenticator()


def get_orchestrator() -> Orchestrator:
    global _orch
    if _orch is None:
        cfg = OrchestratorConfig()
        db_url = os.environ.get("ORCH_DATABASE_URL", cfg.database_url)
        _orch = Orchestrator(config=cfg, database_url=db_url)
    return _orch


def _mcp_auth(auth_token: str = "", tool_name: str = "") -> None:
    """Enforce MCP auth when tokens are configured (network deployments).

    Local stdio deployments without ORCH_MCP_TOKENS rely on process-level trust.
    """
    tokens = _MCP_AUTH.tokens
    if not tokens:
        return
    agent_id = _MCP_AUTH.authenticate(auth_token or None)
    orch = get_orchestrator()
    orch.permissions.ensure_loaded(agent_id, orch._repo())
    perms = orch.permissions
    _MCP_AUTH.authorize_tool(agent_id, tool_name, perms)
    get_orchestrator()._repo().audit("mcp.tool_call", actor=agent_id, details={"tool": tool_name})


# ---- Agents ----
@mcp.tool()
def register_agent(agent_id: str, name: str, provider: str, model: str = "", capabilities: List[str] = [], priority: int = 50, auth_token: str = "") -> dict:
    _mcp_auth(auth_token, "register_agent")
    orch = get_orchestrator()
    from ..core.models import AgentInfo
    from ..core.enums import AgentStatus

    info = AgentInfo(id=agent_id, name=name, provider=provider, model=model, capabilities=set(capabilities), priority=priority)
    orch._repo().upsert_agent(info)
    orch._repo().audit("agent.registered", details={"agent_id": agent_id})
    return info.model_dump()


@mcp.tool()
def list_agents(auth_token: str = "") -> list:
    _mcp_auth(auth_token, "list_agents")
    orch = get_orchestrator()
    return [a.model_dump() for a in orch.list_agents()]


@mcp.tool()
def agent_capabilities(agent_id: str, auth_token: str = "") -> dict:
    _mcp_auth(auth_token, "agent_capabilities")
    orch = get_orchestrator()
    a = orch._repo().get_agent(agent_id)
    if a is None:
        return {"error": "not found"}
    return {"agent_id": a.id, "capabilities": sorted(a.capabilities), "status": a.status.value}


# ---- Projects ----
@mcp.tool()
def create_project(name: str, objective: str, description: str = "", auth_token: str = "") -> dict:
    _mcp_auth(auth_token, "create_project")
    orch = get_orchestrator()
    p = orch.create_project(name, objective, description)
    return p.model_dump()


@mcp.tool()
def project_status(project_id: str, auth_token: str = "") -> dict:
    _mcp_auth(auth_token, "project_status")
    orch = get_orchestrator()
    return orch.verify_project(project_id)


@mcp.tool()
def project_history(project_id: str, auth_token: str = "") -> dict:
    _mcp_auth(auth_token, "project_history")
    orch = get_orchestrator()
    return orch.project_history(project_id)


# ---- Tasks ----
@mcp.tool()
def create_task(project_id: str, title: str, description: str = "", required_capabilities: List[str] = [], dependencies: List[str] = [], acceptance_criteria: List[str] = [], review_required: bool = True, auth_token: str = "") -> dict:
    _mcp_auth(auth_token, "create_task")
    orch = get_orchestrator()
    spec = TaskSpec(title=title, description=description, required_capabilities=set(required_capabilities), dependencies=dependencies, acceptance_criteria=acceptance_criteria, review_required=review_required)
    t = orch.create_task(project_id, spec)
    return t.model_dump()


@mcp.tool()
def list_tasks(project_id: str = "", auth_token: str = "") -> list:
    _mcp_auth(auth_token, "list_tasks")
    orch = get_orchestrator()
    pid = project_id or None
    return [t.model_dump() for t in orch.list_tasks(pid)]


@mcp.tool()
def assign_task(task_id: str, agent_id: str = "", auth_token: str = "") -> dict:
    _mcp_auth(auth_token, "assign_task")
    orch = get_orchestrator()
    t = orch.assign_task(task_id, agent_id or None)
    return t.model_dump()


@mcp.tool()
def available_tasks(project_id: str = "", auth_token: str = "") -> list:
    _mcp_auth(auth_token, "available_tasks")
    orch = get_orchestrator()
    tasks = orch.list_tasks(project_id or None)
    return [t.model_dump() for t in tasks if t.status.value in ("pending", "assigned")]


# ---- Progress / results ----
@mcp.tool()
def report_progress(task_id: str, agent_id: str, progress: float, message: str = "", auth_token: str = "") -> dict:
    _mcp_auth(auth_token, "report_progress")
    orch = get_orchestrator()
    m = orch.send_message(orch.get_task(task_id).project_id, agent_id, {"progress": progress, "message": message}, task_id=task_id, mtype="notification")
    return m.model_dump()


@mcp.tool()
def submit_result(task_id: str, agent_id: str, result: dict, auth_token: str = "") -> dict:
    _mcp_auth(auth_token, "submit_result")
    orch = get_orchestrator()
    t = orch.get_task(task_id)
    t.result = result
    t.status = TaskStatus.IN_REVIEW if t.review_required else TaskStatus.COMPLETED
    if not t.review_required:
        t.completed_at = __import__("datetime").datetime.now(__import__("datetime").timezone.utc)
    t.updated_at = __import__("datetime").datetime.now(__import__("datetime").timezone.utc)
    orch._repo().update_task(t)
    orch._repo().audit("task.result_submitted", project_id=t.project_id, details={"task_id": task_id, "agent_id": agent_id})
    return t.model_dump()


# ---- Messages ----
@mcp.tool()
def send_message(project_id: str, sender_id: str, content: dict, recipient_id: str = "", task_id: str = "", mtype: str = "notification", auth_token: str = "") -> dict:
    _mcp_auth(auth_token, "send_message")
    orch = get_orchestrator()
    m = orch.send_message(project_id, sender_id, content, recipient_id=recipient_id or None, task_id=task_id or None, mtype=mtype)
    return m.model_dump()


# ---- Reviews ----
@mcp.tool()
def request_review(task_id: str, reviewer_agent_id: str, auth_token: str = "") -> dict:
    _mcp_auth(auth_token, "request_review")
    orch = get_orchestrator()
    mid = orch.request_review(task_id, reviewer_agent_id)
    return {"message_id": mid}


@mcp.tool()
def submit_review(task_id: str, reviewer_agent_id: str, verdict: str, comments: str = "", issues: List[str] = [], auth_token: str = "") -> dict:
    _mcp_auth(auth_token, "submit_review")
    orch = get_orchestrator()
    r = orch.submit_review(task_id, reviewer_agent_id, verdict, comments, issues)
    return r.model_dump()


# ---- Decisions ----
@mcp.tool()
def record_decision(project_id: str, title: str, description: str = "", made_by: str = "orchestrator", auth_token: str = "") -> dict:
    _mcp_auth(auth_token, "record_decision")
    orch = get_orchestrator()
    d = orch.record_decision(project_id, title, description, made_by)
    return d.model_dump()


# ---- Test results ----
@mcp.tool()
def record_test_result(project_id: str, name: str, passed: bool, output: str = "", task_id: str = "", auth_token: str = "") -> dict:
    _mcp_auth(auth_token, "record_test_result")
    orch = get_orchestrator()
    t = orch.record_test_result(project_id, name, passed, output, task_id=task_id or None)
    return t.model_dump()


# ---- Checkpoints ----
@mcp.tool()
def create_checkpoint(project_id: str, task_id: str = "", state: dict = {}, ctype: str = "auto", auth_token: str = "") -> dict:
    _mcp_auth(auth_token, "create_checkpoint")
    orch = get_orchestrator()
    from ..core.enums import CheckpointType

    c = orch.create_checkpoint(project_id, task_id or None, CheckpointType(ctype), state)
    return c.model_dump()


# ---- Recovery ----
@mcp.tool()
def recover_interrupted(auth_token: str = "") -> dict:
    _mcp_auth(auth_token, "recover_interrupted")
    orch = get_orchestrator()
    ids = orch.recover_interrupted()
    return {"recovered_task_ids": ids}


# ---- Completion ----
@mcp.tool()
def verify_completion(project_id: str, auth_token: str = "") -> dict:
    _mcp_auth(auth_token, "verify_completion")
    orch = get_orchestrator()
    return orch.verify_project(project_id)


def main():
    transport = os.environ.get("ORCH_MCP_TRANSPORT", "stdio")
    if transport != "stdio" and not os.environ.get("ORCH_MCP_TOKENS"):
        raise SystemExit("MCP server refuses to start: non-stdio transport requires ORCH_MCP_TOKENS")
    mcp.run()


if __name__ == "__main__":
    main()
