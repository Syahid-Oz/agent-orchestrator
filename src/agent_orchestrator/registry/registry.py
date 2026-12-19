"""Agent registry: registration, capability discovery, health."""
from __future__ import annotations

import asyncio
from typing import Dict, List, Optional, Set

from ..adapters.base import AgentAdapter
from ..core.enums import AgentStatus
from ..core.models import AgentInfo
from ..memory.repository import Repository


class AgentRegistry:
    def __init__(self, repo: Repository):
        self.repo = repo
        self._adapters: Dict[str, AgentAdapter] = {}

    def register(self, adapter: AgentAdapter, priority: int = 50, max_concurrent: int = 1) -> AgentInfo:
        info = adapter.to_agent_info(priority=priority, max_concurrent=max_concurrent)
        self._adapters[adapter.agent_id] = adapter
        self.repo.upsert_agent(info)
        return info

    def unregister(self, agent_id: str) -> None:
        self._adapters.pop(agent_id, None)
        self.repo.delete_agent(agent_id)

    def get_adapter(self, agent_id: str) -> Optional[AgentAdapter]:
        return self._adapters.get(agent_id)

    def get_info(self, agent_id: str) -> Optional[AgentInfo]:
        return self.repo.get_agent(agent_id)

    def list_agents(self) -> List[AgentInfo]:
        return self.repo.list_agents()

    def list_adapters(self) -> List[AgentAdapter]:
        return list(self._adapters.values())

    async def health_check(self, agent_id: str) -> bool:
        adapter = self._adapters.get(agent_id)
        if adapter is None:
            return False
        try:
            ok = await adapter.health_check()
        except Exception:
            ok = False
        info = self.repo.get_agent(agent_id)
        if info is not None:
            from ..core.enums import AgentStatus

            info.status = AgentStatus.AVAILABLE if ok else AgentStatus.ERROR
            self.repo.upsert_agent(info)
        return ok

    async def health_check_all(self) -> Dict[str, bool]:
        results = {}
        for aid in list(self._adapters.keys()):
            results[aid] = await self.health_check(aid)
        return results

    def find_capable(self, capabilities: Set[str], available_only: bool = True) -> List[AgentInfo]:
        agents = self.repo.list_agents()
        out = []
        for a in agents:
            if available_only and a.status.value not in ("available",):
                # still include busy? for assignment prefer available
                pass
            if capabilities.issubset(a.capabilities):
                out.append(a)
        # sort by priority desc
        out.sort(key=lambda x: x.priority, reverse=True)
        return out
