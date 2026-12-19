"""Dependency manager for tasks."""
from __future__ import annotations

from typing import List, Set

from ..core.models import Task
from ..core.enums import TaskStatus


class DependencyManager:
    def __init__(self, tasks: dict):
        # tasks: id -> Task
        self.tasks = tasks

    def can_run(self, task: Task) -> bool:
        for dep_id in task.dependencies:
            dep = self.tasks.get(dep_id)
            if dep is None:
                return False
            if dep.status != TaskStatus.COMPLETED:
                return False
        return True

    def blocked_tasks(self) -> List[Task]:
        out = []
        for t in self.tasks.values():
            if t.status == TaskStatus.PENDING and not self.can_run(t):
                out.append(t)
        return out

    def dependents(self, task_id: str) -> List[Task]:
        return [t for t in self.tasks.values() if task_id in t.dependencies]

    def has_cycle(self) -> bool:
        # Kahn's algorithm
        indeg = {tid: 0 for tid in self.tasks}
        for t in self.tasks.values():
            for dep in t.dependencies:
                if dep in indeg:
                    indeg[t.id] += 0  # placeholder
        # build adjacency
        adj = {tid: [] for tid in self.tasks}
        indegree = {tid: 0 for tid in self.tasks}
        for t in self.tasks.values():
            for dep in t.dependencies:
                if dep in self.tasks:
                    adj[dep].append(t.id)
                    indegree[t.id] += 1
        from collections import deque

        q = deque([tid for tid in self.tasks if indegree[tid] == 0])
        count = 0
        while q:
            n = q.popleft()
            count += 1
            for m in adj[n]:
                indegree[m] -= 1
                if indegree[m] == 0:
                    q.append(m)
        return count != len(self.tasks)

    def topological_order(self) -> List[str]:
        adj = {tid: [] for tid in self.tasks}
        indegree = {tid: 0 for tid in self.tasks}
        for t in self.tasks.values():
            for dep in t.dependencies:
                if dep in self.tasks:
                    adj[dep].append(t.id)
                    indegree[t.id] += 1
        from collections import deque

        q = deque(sorted([tid for tid in self.tasks if indegree[tid] == 0]))
        order = []
        while q:
            n = q.popleft()
            order.append(n)
            for m in sorted(adj[n]):
                indegree[m] -= 1
                if indegree[m] == 0:
                    q.append(m)
        return order
