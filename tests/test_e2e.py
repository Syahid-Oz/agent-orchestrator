import asyncio
import os
import tempfile

import pytest

from agent_orchestrator.adapters.echo import EchoAgentAdapter
from agent_orchestrator.adapters.shell import ShellAgentAdapter
from agent_orchestrator.config.settings import OrchestratorConfig
from agent_orchestrator.core.engine import Orchestrator
from agent_orchestrator.core.enums import TaskStatus


@pytest.fixture
def orch(tmp_path):
    db = f"sqlite:///{tmp_path}/test.db"
    cfg = OrchestratorConfig(database_url=db)
    o = Orchestrator(config=cfg, database_url=db)
    # register two adapters
    o.register_agent(EchoAgentAdapter("echo1", capabilities={"code_generation", "testing", "code_review"}), priority=10, permissions={"file_read","file_write","mcp_tool"})
    o.register_agent(ShellAgentAdapter("shell1", command_template="echo done {title}", capabilities={"code_generation", "testing", "git"}), priority=5, permissions={"terminal_execute","file_read"})
    return o


def test_two_adapters_registered(orch):
    agents = orch.list_agents()
    assert len(agents) == 2
    ids = {a.id for a in agents}
    assert ids == {"echo1", "shell1"}


def test_capability_discovery(orch):
    caps = orch._repo().get_agent("echo1").capabilities
    assert "code_generation" in caps


def test_task_assignment(orch):
    p = orch.create_project("P", "objective")
    t = orch.create_task(p.id, __import__("agent_orchestrator.core.models", fromlist=["TaskSpec"]).TaskSpec(title="T1", required_capabilities={"code_generation"}))
    orch.assign_task(t.id)
    t2 = orch.get_task(t.id)
    assert t2.assigned_agent_id in ("echo1", "shell1")
    assert t2.status.value == "assigned"


@pytest.mark.asyncio
async def test_concurrent_execution(orch):
    p = orch.create_project("P2", "objective")
    t1 = orch.create_task(p.id, __import__("agent_orchestrator.core.models", fromlist=["TaskSpec"]).TaskSpec(title="A", required_capabilities={"code_generation"}))
    t2 = orch.create_task(p.id, __import__("agent_orchestrator.core.models", fromlist=["TaskSpec"]).TaskSpec(title="B", required_capabilities={"code_generation"}))
    orch.assign_task(t1.id)
    orch.assign_task(t2.id)
    results = await orch.run_ready_tasks(p.id, max_concurrent=2)
    assert len(results) == 2
    for r in results:
        assert r.status.value == "succeeded"
    tasks = orch.list_tasks(p.id)
    assert all(t.status.value in ("in_review", "completed") for t in tasks)


def test_persistence(tmp_path):
    db = f"sqlite:///{tmp_path}/persist.db"
    cfg = OrchestratorConfig(database_url=db)
    o = Orchestrator(config=cfg, database_url=db)
    o.register_agent(EchoAgentAdapter("echo1"), priority=10, permissions={"file_read","file_write","mcp_tool"})
    p = o.create_project("P", "obj")
    o.create_task(p.id, __import__("agent_orchestrator.core.models", fromlist=["TaskSpec"]).TaskSpec(title="T"))
    # new instance
    o2 = Orchestrator(config=cfg, database_url=db)
    assert len(o2.list_projects()) == 1
    assert len(o2.list_tasks(p.id)) == 1


def test_messages(orch):
    p = orch.create_project("P3", "obj")
    m = orch.send_message(p.id, "agentA", {"hi": 1}, recipient_id="agentB", mtype="request")
    msgs = orch.list_messages(p.id, recipient_id="agentB")
    assert len(msgs) >= 1


def test_review_and_completion(orch):
    p = orch.create_project("P4", "obj")
    t = orch.create_task(p.id, __import__("agent_orchestrator.core.models", fromlist=["TaskSpec"]).TaskSpec(title="T", review_required=True))
    orch.assign_task(t.id, "echo1")
    import asyncio
    asyncio.run(orch.run_task(t.id))
    # submit review approved
    r = orch.submit_review(t.id, "echo1", "approved")
    assert r.verdict.value == "approved"
    assert orch.get_task(t.id).status.value == "completed"
    v = orch.verify_project(p.id)
    assert v["status"] == "complete"


def test_recovery(orch):
    p = orch.create_project("P5", "obj")
    t = orch.create_task(p.id, __import__("agent_orchestrator.core.models", fromlist=["TaskSpec"]).TaskSpec(title="T"))
    # simulate stuck running
    t.status = TaskStatus.RUNNING
    orch._repo().update_task(t)
    recovered = orch.recover_interrupted()
    assert t.id in recovered
    assert orch.get_task(t.id).status.value == "pending"


def test_git_integration(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "file.txt").write_text("hi")
    orch_db = f"sqlite:///{tmp_path}/g.db"
    cfg = OrchestratorConfig(database_url=orch_db)
    o = Orchestrator(config=cfg, database_url=orch_db)
    p = o.create_project("G", "obj")
    g = o.git_commit(p.id, str(repo), "init")
    assert g is not None
    assert g.commit_hash
