import asyncio
import os
import tempfile
import time

from agent_orchestrator.adapters.echo import EchoAgentAdapter
from agent_orchestrator.config.settings import OrchestratorConfig
from agent_orchestrator.core.engine import Orchestrator
from agent_orchestrator.core.enums import TaskStatus
from agent_orchestrator.core.models import TaskSpec
from agent_orchestrator.security.permissions import Permission
from agent_orchestrator.adapters.base import AgentAdapter, ExecutionStatus as ExecStatus
from agent_orchestrator.core.enums import ExecutionStatus
import asyncio


def _setup():
    tmp = tempfile.mkdtemp()
    db = os.path.join(tmp, "t.db")
    url = f"sqlite:///{db}"
    cfg = OrchestratorConfig(database_url=url)
    orch = Orchestrator(config=cfg, database_url=url)
    return orch, tmp


def test_stale_worker_task_reassigned():
    orch, tmp = _setup()
    agent_a = EchoAgentAdapter("agent_a", capabilities={"code_generation"}, delay=0.01)
    agent_b = EchoAgentAdapter("agent_b", capabilities={"code_generation"}, delay=0.01)
    orch.register_agent(agent_a, priority=10, permissions={"file_write"})
    orch.register_agent(agent_b, priority=5, permissions={"file_write"})

    p = orch.create_project("P", "obj")
    t = orch.create_task(p.id, TaskSpec(title="T", required_capabilities={"code_generation"}))
    orch.assign_task(t.id, "agent_a")
    t = orch.get_task(t.id)

    # simulate running on agent_a
    t.status = TaskStatus.RUNNING
    orch._repo().update_task(t)
    orch.heartbeats.beat("agent_a")
    orch.heartbeats.stale_after = 0
    time.sleep(0.01)

    reassigned = orch.recover_stale_workers()
    assert t.id in reassigned
    assert orch.get_task(t.id).assigned_agent_id == "agent_b"
    assert orch.get_task(t.id).status.value in ("assigned", "pending")

    # run completes on new agent
    orch.get_task(t.id).status = TaskStatus.ASSIGNED
    orch._repo().update_task(orch.get_task(t.id))
    ex = asyncio.run(orch.run_task(t.id))
    assert ex.status.value == "succeeded"
    assert orch.get_task(t.id).status.value in ("completed", "in_review")


def test_stale_reassignment_no_duplicate_execution():
    orch, tmp = _setup()
    agent_a = EchoAgentAdapter("agent_a", capabilities={"code_generation"}, delay=0.01)
    agent_b = EchoAgentAdapter("agent_b", capabilities={"code_generation"}, delay=0.01)
    orch.register_agent(agent_a, priority=10, permissions={"file_write"})
    orch.register_agent(agent_b, priority=5, permissions={"file_write"})

    p = orch.create_project("P", "obj")
    t = orch.create_task(p.id, TaskSpec(title="T", required_capabilities={"code_generation"}))
    orch.assign_task(t.id, "agent_a")
    t = orch.get_task(t.id)
    t.status = TaskStatus.RUNNING
    orch._repo().update_task(t)
    from agent_orchestrator.core.models import ExecutionRecord
    from agent_orchestrator.core.enums import ExecutionStatus
    ex = ExecutionRecord(id="exec_x", task_id=t.id, agent_id="agent_a", status=ExecutionStatus.RUNNING)
    orch._repo().create_execution(ex)

    orch.heartbeats.beat("agent_a")
    orch.heartbeats.stale_after = 0
    import time as _t
    _t.sleep(0.01)

    orch.recover_stale_workers()
    # running execution marked failed
    exs = orch._repo().list_executions(t.id)
    assert all(e.status.value != "running" for e in exs)

    # re-run does not raise duplicate
    orch.get_task(t.id)
    t2 = orch.get_task(t.id)
    if t2.status.value == "pending":
        orch.assign_task(t2.id, "agent_b")
    ex2 = asyncio.run(orch.run_task(t2.id))
    assert ex2.status.value == "succeeded"


def test_completed_task_never_reassigned():
    orch, tmp = _setup()
    agent_a = EchoAgentAdapter("agent_a", capabilities={"code_generation"})
    agent_b = EchoAgentAdapter("agent_b", capabilities={"code_generation"})
    orch.register_agent(agent_a, priority=10, permissions={"file_write"})
    orch.register_agent(agent_b, priority=5, permissions={"file_write"})

    p = orch.create_project("P", "obj")
    t = orch.create_task(p.id, TaskSpec(title="T", required_capabilities={"code_generation"}, review_required=False))
    orch.assign_task(t.id, "agent_a")
    asyncio.run(orch.run_task(t.id))
    assert orch.get_task(t.id).status.value == "completed"
    before = orch.get_task(t.id).assigned_agent_id

    orch.heartbeats.beat("agent_a")
    orch.heartbeats.stale_after = 0
    import time as _t
    _t.sleep(0.01)
    orch.recover_stale_workers()
    assert orch.get_task(t.id).assigned_agent_id == before
    assert orch.get_task(t.id).status.value == "completed"


def test_stale_reassignment_persisted_across_restart():
    orch, tmp = _setup()
    agent_a = EchoAgentAdapter("agent_a", capabilities={"code_generation"})
    agent_b = EchoAgentAdapter("agent_b", capabilities={"code_generation"})
    orch.register_agent(agent_a, priority=10, permissions={"file_write"})
    orch.register_agent(agent_b, priority=5, permissions={"file_write"})

    p = orch.create_project("P", "obj")
    t = orch.create_task(p.id, TaskSpec(title="T", required_capabilities={"code_generation"}))
    orch.assign_task(t.id, "agent_a")
    t = orch.get_task(t.id)
    t.status = TaskStatus.RUNNING
    orch._repo().update_task(t)

    orch.heartbeats.beat("agent_a")
    orch.heartbeats.stale_after = 0
    import time as _t
    _t.sleep(0.01)
    orch.recover_stale_workers()

    url = orch.config.database_url
    orch2 = Orchestrator(config=OrchestratorConfig(database_url=url), database_url=url)
    assert orch2.get_task(t.id).assigned_agent_id == "agent_b"

class _SlowAgent(AgentAdapter):
    required_permissions = {Permission.FILE_WRITE}

    def __init__(self, agent_id, delay=0.3):
        super().__init__(agent_id, agent_id, provider="slow", model="slow-1")
        self.delay = delay
        self.cancelled_ids = set()
        self._caps = {"code_generation"}

    @property
    def capabilities(self):
        return set(self._caps)

    async def health_check(self):
        return True

    async def execute(self, task, context=None):
        ex = self._make_execution(task, self.agent_id, attempt=task.attempts + 1 if hasattr(task, "attempts") else 1)
        ex.status = ExecutionStatus.RUNNING
        ex.started_at = __import__("datetime").datetime.now(__import__("datetime").timezone.utc)
        await asyncio.sleep(self.delay)
        if self.cancelled_ids:
            ex.status = ExecutionStatus.SUCCEEDED
            ex.output = {"summary": "late result", "files_changed": []}
        else:
            ex.status = ExecutionStatus.SUCCEEDED
            ex.output = {"summary": "done", "files_changed": []}
        ex.completed_at = __import__("datetime").datetime.now(__import__("datetime").timezone.utc)
        return ex

    async def get_status(self, execution_id):
        return ExecutionStatus.SUCCEEDED

    async def get_output(self, execution_id):
        return {"summary": "done"}

    def cancel(self, execution_id):
        self.cancelled_ids.add(execution_id)
        return True


def test_slow_worker_with_heartbeats_not_stale():
    orch, tmp = _setup()
    agent_a = EchoAgentAdapter("agent_a", capabilities={"code_generation"}, delay=0.01)
    agent_b = EchoAgentAdapter("agent_b", capabilities={"code_generation"}, delay=0.01)
    orch.register_agent(agent_a, priority=10, permissions={"file_write"})
    orch.register_agent(agent_b, priority=5, permissions={"file_write"})

    p = orch.create_project("P", "obj")
    t = orch.create_task(p.id, TaskSpec(title="T", required_capabilities={"code_generation"}))
    orch.assign_task(t.id, "agent_a")
    t = orch.get_task(t.id)

    # worker keeps beating heartbeats; stale threshold generous
    orch.heartbeats.stale_after = 10.0
    for _ in range(3):
        orch.heartbeats.beat("agent_a")
        import time as _t
        _t.sleep(0.01)

    reassigned = orch.recover_stale_workers()
    assert reassigned == []
    assert orch.get_task(t.id).assigned_agent_id == "agent_a"
    assert orch.heartbeats.is_stale("agent_a") is False


def test_stale_reassignment_cancels_old_execution_and_ignores_late_result():
    orch, tmp = _setup()
    agent_a = _SlowAgent("agent_a", delay=0.3)
    agent_b = EchoAgentAdapter("agent_b", capabilities={"code_generation"}, delay=0.01)
    orch.register_agent(agent_a, priority=10, permissions={"file_write"})
    orch.register_agent(agent_b, priority=5, permissions={"file_write"})

    p = orch.create_project("P", "obj")
    t = orch.create_task(p.id, TaskSpec(title="T", required_capabilities={"code_generation"}, review_required=False))
    orch.assign_task(t.id, "agent_a")
    t = orch.get_task(t.id)

    orch.heartbeats.beat("agent_a")

    async def main():
        old_run = asyncio.ensure_future(orch.run_task(t.id))
        await asyncio.sleep(0.05)
        # make worker stale and reassign
        orch.heartbeats.stale_after = 0
        import time as _t
        _t.sleep(0.01)
        orch.recover_stale_workers()
        # adapter.cancel should have been called
        assert len(agent_a.cancelled_ids) >= 1
        await old_run  # late result must not overwrite assignment
        mid_task = orch.get_task(t.id)
        assert not (isinstance(mid_task.result, dict) and mid_task.result.get("summary") == "late result")
        # run on new agent
        t2 = orch.get_task(t.id)
        if t2.status.value == "pending":
            orch.assign_task(t2.id, "agent_b")
        ex2 = await orch.run_task(t2.id)
        return ex2

    ex2 = asyncio.run(main())
    assert ex2.status.value == "succeeded"
    # late result ignored: task completed by new agent, not marked with late output
    task = orch.get_task(t.id)
    assert task.assigned_agent_id == "agent_b"
    assert task.status.value == "completed"
