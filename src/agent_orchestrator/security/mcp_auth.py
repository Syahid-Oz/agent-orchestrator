"""MCP authentication and authorization helpers."""
from __future__ import annotations

import hmac
import os
from typing import Dict, Optional, Set

from .permissions import Permission, PermissionRegistry


class MCPAuthError(Exception):
    pass


class MCPAuthenticator:
    def __init__(self, tokens: Optional[Dict[str, str]] = None):
        # token -> agent_id
        self.tokens = tokens or {}
        # load from env if present: ORCH_MCP_TOKENS="token:agent,token2:agent2"
        env = os.environ.get("ORCH_MCP_TOKENS")
        if env:
            for pair in env.split(","):
                if ":" in pair:
                    tok, aid = pair.split(":", 1)
                    self.tokens[tok.strip()] = aid.strip()

    def authenticate(self, token: Optional[str]) -> str:
        if not token:
            raise MCPAuthError("missing token")
        # constant-time compare
        for t, aid in self.tokens.items():
            if hmac.compare_digest(t, token):
                return aid
        raise MCPAuthError("invalid token")

    def authorize_tool(self, agent_id: str, tool_name: str, perms: PermissionRegistry) -> None:
        p = perms.get(agent_id)
        if not p.has(Permission.MCP_TOOL):
            raise MCPAuthError(f"agent {agent_id} not allowed to use MCP tools")
        # tool-level: map tool to required permission
        tool_perms = {
            "create_project": Permission.FILE_WRITE,
            "create_task": Permission.FILE_WRITE,
            "run": Permission.TERMINAL_EXECUTE,
        }
        req = tool_perms.get(tool_name)
        if req is not None and not p.has(req):
            raise MCPAuthError(f"agent {agent_id} lacks {req.value} for {tool_name}")


def audit_log(action: str, actor: str, details: dict) -> dict:
    return {"action": action, "actor": actor, "details": details}
