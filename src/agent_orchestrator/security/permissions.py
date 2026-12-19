"""Agent permission system."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, Set


class Permission(str, Enum):
    READ_ONLY = "read_only"
    FILE_READ = "file_read"
    FILE_WRITE = "file_write"
    TERMINAL_EXECUTE = "terminal_execute"
    GIT_READ = "git_read"
    GIT_WRITE = "git_write"
    MCP_TOOL = "mcp_tool"
    NETWORK = "network"


@dataclass
class AgentPermissions:
    agent_id: str
    granted: Set[Permission] = field(default_factory=set)
    allowed_paths: Set[str] = field(default_factory=set)  # project-scoped roots
    allowed_commands: Set[str] = field(default_factory=set)  # allowlist of executables

    def has(self, perm: Permission) -> bool:
        if Permission.READ_ONLY in self.granted and perm in (Permission.FILE_READ, Permission.GIT_READ):
            return True
        return perm in self.granted

    def require(self, perm: Permission) -> None:
        if not self.has(perm):
            raise PermissionError(f"agent {self.agent_id} lacks {perm.value}")

    def can_access_path(self, path: str) -> bool:
        from pathlib import Path

        try:
            p = Path(path).resolve()
        except Exception:
            return False
        for root in self.allowed_paths:
            try:
                rp = Path(root).resolve()
                if p == rp or rp in p.parents:
                    return True
            except Exception:
                continue
        return False


class PermissionRegistry:
    def __init__(self):
        self._perms: Dict[str, AgentPermissions] = {}

    def grant(self, agent_id: str, permissions: Set[Permission], allowed_paths=None, allowed_commands=None) -> AgentPermissions:
        ap = AgentPermissions(
            agent_id=agent_id,
            granted=set(permissions),
            allowed_paths=set(allowed_paths or []),
            allowed_commands=set(allowed_commands or []),
        )
        self._perms[agent_id] = ap
        return ap

    def get(self, agent_id: str) -> AgentPermissions:
        if agent_id not in self._perms:
            # default: no permissions
            self._perms[agent_id] = AgentPermissions(agent_id=agent_id)
        return self._perms[agent_id]

    def ensure_loaded(self, agent_id: str, repo) -> None:
        if agent_id in self._perms:
            return
        try:
            info = repo.get_agent(agent_id)
        except Exception:
            info = None
        if info is None:
            self._perms[agent_id] = AgentPermissions(agent_id=agent_id)
            return
        from ..security.permissions import Permission

        perm_objs = set()
        for p in getattr(info, "permissions", set()) or set():
            try:
                perm_objs.add(Permission(p))
            except Exception:
                pass
        self.grant(agent_id, perm_objs, allowed_paths=getattr(info, "allowed_paths", set()) or set(), allowed_commands=getattr(info, "allowed_commands", set()) or set())

    def revoke(self, agent_id: str) -> None:
        self._perms.pop(agent_id, None)
