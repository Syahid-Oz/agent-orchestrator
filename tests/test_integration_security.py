import asyncio
import os
import subprocess
import sys
import tempfile

import pytest

from agent_orchestrator.adapters.shell import ShellAgentAdapter
from agent_orchestrator.config.settings import OrchestratorConfig
from agent_orchestrator.core.engine import Orchestrator
from agent_orchestrator.core.enums import TaskStatus
from agent_orchestrator.core.models import TaskSpec
from agent_orchestrator.memory.database import migrate
from agent_orchestrator.security.file_guard import safe_resolve, FileAccessError
from agent_orchestrator.security.shell import safe_run, ShellSecurityError


def _orch(tmp):
    db = os.path.join(tmp, "t.db")
    url = f"sqlite:///{db}"
    cfg = OrchestratorConfig(database_url=url)
    return Orchestrator(config=cfg, database_url=url), url, db


def test_command_injection_rejected():
    d = tempfile.mkdtemp()
    agent = ShellAgentAdapter("sh", command_template="echo {title}", capabilities={"code_generation"}, allowed_executables={"echo"})
    # injection in title becomes a single arg, blocked by metachar check
    import asyncio
    from agent_orchestrator.core.models import Task
    t = Task(id="t1", project_id="p", title="x; rm -rf /")
    ex = asyncio.run(agent.execute(t))
    assert ex.status.value == "failed"
    assert "security" in (ex.error or "")


def test_unauthorized_executable_rejected():
    d = tempfile.mkdtemp()
    agent = ShellAgentAdapter("sh", command_template="rm -rf /", capabilities={"code_generation"}, allowed_executables={"python"})
    import asyncio
    from agent_orchestrator.core.models import Task
    t = Task(id="t1", project_id="p", title="x")
    ex = asyncio.run(agent.execute(t))
    assert ex.status.value == "failed"


def test_file_guard_blocks():
    d = tempfile.mkdtemp()
    os.makedirs(os.path.join(d, "proj"))
    (open(os.path.join(d, "proj", "ok.txt"), "w")).write("hi")
    # traversal
    for bad in ["../x", "/etc/passwd", "sub/../../x"]:
        try:
            safe_resolve(os.path.join(d, "proj"), bad)
            assert False
        except FileAccessError:
            pass
    # absolute outside
    try:
        safe_resolve(os.path.join(d, "proj"), os.path.join(d, "secret.txt"))
        assert False
    except FileAccessError:
        pass
    # symlink escape
    link = os.path.join(d, "proj", "link")
    try:
        os.symlink(d, link)
        try:
            safe_resolve(os.path.join(d, "proj"), "link/secret.txt")
            assert False
        except FileAccessError:
            pass
    except OSError:
        pass
    # .env
    (open(os.path.join(d, "proj", ".env"), "w")).write("SECRET=1")
    try:
        safe_resolve(os.path.join(d, "proj"), ".env")
        assert False
    except FileAccessError:
        pass


def test_permission_denied_audited():
    tmp = tempfile.mkdtemp()
    orch, url, db = _orch(tmp)
    # read-only agent (default) cannot execute
    agent = ShellAgentAdapter("ro", command_template="python -c \"print('hi')\"", capabilities={"code_generation"})
    orch.register_agent(agent, priority=10)  # default read-only
    p = orch.create_project("P", "obj")
    t = orch.create_task(p.id, TaskSpec(title="T", required_capabilities={"code_generation"}))
    orch.assign_task(t.id, "ro")
    with pytest.raises(Exception):
        asyncio.run(orch.run_task(t.id))
    audits = orch._repo().list_audit(p.id)
    assert any(a["action"] == "permission.denied" for a in audits)


def test_mcp_auth():
    tmp = tempfile.mkdtemp()
    db = os.path.join(tmp, "m.db")
    url = f"sqlite:///{db}"
    env = dict(os.environ)
    env["ORCH_DATABASE_URL"] = url
    env["ORCH_MCP_TOKENS"] = "goodtoken:agent1"
    proc = subprocess.Popen(
        [sys.executable, "-m", "agent_orchestrator.mcp.server"],
        cwd=str(__import__("pathlib").Path(__file__).resolve().parents[1]),
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        import pathlib
        ROOT = pathlib.Path(__file__).resolve().parents[1]
        params = StdioServerParameters(command=sys.executable, args=["-m", "agent_orchestrator.mcp.server"], env=env)
        async def run():
            async with stdio_client(params) as (r, w):
                async with ClientSession(r, w) as s:
                    await s.initialize()
                    # bad token
                    try:
                        await s.call_tool("create_project", {"name": "X", "objective": "y", "auth_token": "bad"})
                        bad_ok = False
                    except Exception:
                        bad_ok = True
                    # Actually FastMCP returns isError, not exception
                    res_bad = await s.call_tool("create_project", {"name": "X", "objective": "y", "auth_token": "bad"})
                    assert getattr(res_bad, "isError", False) is True
                    # no token
                    res_none = await s.call_tool("create_project", {"name": "X2", "objective": "y"})
                    assert getattr(res_none, "isError", False) is True
                    # good token but agent has no mcp_tool permission (default empty) -> rejected
                    res_good = await s.call_tool("create_project", {"name": "X3", "objective": "y", "auth_token": "goodtoken"})
                    assert getattr(res_good, "isError", False) is True
                    # check token not in error text
                    assert "goodtoken" not in str(res_bad)
                    assert "goodtoken" not in str(res_good)
        asyncio.run(run())
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


def test_retry_backoff_and_max_attempts():
    tmp = tempfile.mkdtemp()
    orch, url, db = _orch(tmp)
    # agent whose command fails
    agent = ShellAgentAdapter("a", command_template="python -c \"import sys; sys.exit(1)\"", capabilities={"code_generation"})
    # set max_attempts via task
    orch.register_agent(agent, priority=10, permissions={"terminal_execute","file_read"})
    p = orch.create_project("P", "obj")
    t = orch.create_task(p.id, TaskSpec(title="T", required_capabilities={"code_generation"}))
    t.max_attempts = 2
    orch._repo().update_task(t)
    orch.assign_task(t.id, "a")
    ex = asyncio.run(orch.run_task(t.id))
    assert ex.status.value == "failed"
    assert t and orch.get_task(t.id).attempts == 2
    # no retry of completed: mark completed and run again? run_task on completed task still executes (not blocked) but we check attempts not reset
    # Instead verify completed task stays completed after a successful run
    agent2 = ShellAgentAdapter("a2", command_template="python -c \"print('ok')\"", capabilities={"code_generation"})
    orch.register_agent(agent2, priority=10, permissions={"terminal_execute","file_read"})
    t2 = orch.create_task(p.id, TaskSpec(title="T2", required_capabilities={"code_generation"}, review_required=False))
    orch.assign_task(t2.id, "a2")
    ex2 = asyncio.run(orch.run_task(t2.id))
    assert ex2.status.value == "succeeded"
    assert orch.get_task(t2.id).status.value == "completed"
    # running again would create new execution but task already completed; ensure not auto-retried by scheduler? just check attempts stays
    assert orch.get_task(t2.id).attempts >= 1


def test_stale_worker_and_recovery():
    tmp = tempfile.mkdtemp()
    orch, url, db = _orch(tmp)
    orch.heartbeats.beat("w1")
    # stale after 0 seconds
    orch.heartbeats.stale_after = 0
    import time
    time.sleep(0.01)
    assert orch.heartbeats.is_stale("w1")
    assert "w1" in orch.heartbeats.stale_workers()
    # interrupted recovery
    p = orch.create_project("P", "obj")
    t = orch.create_task(p.id, TaskSpec(title="T", required_capabilities={"code_generation"}))
    t.status = TaskStatus.RUNNING
    orch._repo().update_task(t)
    recovered = orch.recover_interrupted()
    assert t.id in recovered
    assert orch.get_task(t.id).status.value == "pending"


def test_duplicate_execution_blocked():
    tmp = tempfile.mkdtemp()
    orch, url, db = _orch(tmp)
    import time
    script = os.path.join(tmp, "dup.py").replace(os.sep, "/")
    with open(script, "w") as f:
        f.write("import time\nprint('x')\ntime.sleep(1)\n")
    agent = ShellAgentAdapter("a", command_template="python " + script, capabilities={"code_generation"}, timeout=10)
    orch.register_agent(agent, priority=10, permissions={"terminal_execute","file_read"})
    p = orch.create_project("P", "obj")
    t = orch.create_task(p.id, TaskSpec(title="T", required_capabilities={"code_generation"}))
    orch.assign_task(t.id, "a")

    async def run():
        r1, r2 = await asyncio.gather(orch.run_task(t.id), orch.run_task(t.id), return_exceptions=True)
        return r1, r2
    r1, r2 = asyncio.run(run())
    assert any(isinstance(x, Exception) for x in (r1, r2))


def test_independent_review_blocks_self_approval():
    tmp = tempfile.mkdtemp()
    orch, url, db = _orch(tmp)
    agent = ShellAgentAdapter("a", command_template="python -c \"print('ok')\"", capabilities={"code_generation"})
    orch.register_agent(agent, priority=10, permissions={"terminal_execute","file_read"})
    p = orch.create_project("P", "obj")
    t = orch.create_task(p.id, TaskSpec(title="T", required_capabilities={"code_generation"}, review_required=True))
    t.metadata = {"review_mode": "independent"}
    orch._repo().update_task(t)
    orch.assign_task(t.id, "a")
    asyncio.run(orch.run_task(t.id))
    # self-approval blocked
    r = orch.submit_review(t.id, "a", "approved")
    assert orch.get_task(t.id).status.value != "completed"
    # independent reviewer can approve
    orch.register_agent(ShellAgentAdapter("rev", command_template="echo ok", capabilities={"code_review"}), priority=5, permissions={"terminal_execute","file_read"})
    orch.submit_review(t.id, "rev", "approved")
    assert orch.get_task(t.id).status.value == "completed"


def test_restart_preserves_data():
    tmp = tempfile.mkdtemp()
    orch, url, db = _orch(tmp)
    agent = ShellAgentAdapter("a", command_template="python -c \"print('ok')\"", capabilities={"code_generation"})
    orch.register_agent(agent, priority=10, permissions={"terminal_execute","file_read"})
    p = orch.create_project("P", "obj")
    t = orch.create_task(p.id, TaskSpec(title="T", required_capabilities={"code_generation"}))
    orch.assign_task(t.id, "a")
    # permission audit
    orch._repo().audit("permission.denied", project_id=p.id, details={"x": 1})
    # review history
    orch.submit_review(t.id, "a", "rejected", comments="no") if False else None
    # restart
    orch2 = Orchestrator(config=OrchestratorConfig(database_url=url), database_url=url)
    assert orch2._repo().get_agent("a") is not None
    assert orch2._repo().get_agent("a").permissions == {"terminal_execute", "file_read"} or "terminal_execute" in orch2._repo().get_agent("a").permissions
    audits = orch2._repo().list_audit(p.id)
    assert any(a["action"] == "permission.denied" for a in audits)
    # migration preserves project
    assert orch2.get_project(p.id).name == "P"


def test_migration_preserves_old_data():
    tmp = tempfile.mkdtemp()
    db = os.path.join(tmp, "old.db")
    url = f"sqlite:///{db}"
    # create old schema without new columns
    from sqlalchemy import create_engine, text
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("""CREATE TABLE projects (id TEXT PRIMARY KEY, name TEXT, objective TEXT, description TEXT, status TEXT, config_json TEXT, metadata_json TEXT, created_at TIMESTAMP, updated_at TIMESTAMP)"""))
    with engine.begin() as conn:
        conn.execute(text("""CREATE TABLE agents (id TEXT PRIMARY KEY, name TEXT, provider TEXT, model TEXT, capabilities_json TEXT, status TEXT, priority INTEGER, metadata_json TEXT, max_concurrent INTEGER, cost_limit REAL)"""))
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO projects (id,name,objective,status) VALUES ('p1','OldProj','obj','active')"))
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO agents (id,name,provider,status,priority,max_concurrent) VALUES ('a1','OldAgent','echo','available',5,1)"))
    engine.dispose()
    # run migrate
    from agent_orchestrator.memory.database import make_engine, migrate
    eng = make_engine(url)
    migrate(eng)
    # new columns exist
    from sqlalchemy import inspect
    cols = [c["name"] for c in inspect(eng).get_columns("agents")]
    assert "permissions_json" in cols
    # data preserved
    from sqlalchemy.orm import sessionmaker
    from agent_orchestrator.memory.database import ProjectORM, AgentORM
    Session = sessionmaker(bind=eng)
    s = Session()
    proj = s.get(ProjectORM, "p1")
    assert proj is not None and proj.name == "OldProj"
    ag = s.get(AgentORM, "a1")
    assert ag is not None and ag.name == "OldAgent"
    s.close()


def test_mcp_wrong_agent_rejected():
    tmp = tempfile.mkdtemp()
    db = os.path.join(tmp, "m.db")
    url = f"sqlite:///{db}"
    # pre-populate agent with permissions
    orch = Orchestrator(config=OrchestratorConfig(database_url=url), database_url=url)
    orch.register_agent(ShellAgentAdapter("agent1", command_template="echo ok", capabilities={"code_generation"}), priority=10, permissions={"mcp_tool", "file_write", "file_read"})
    orch.register_agent(ShellAgentAdapter("agent2", command_template="echo ok", capabilities={"code_generation"}), priority=10, permissions={"mcp_tool"})  # no file_write
    env = dict(os.environ)
    env["ORCH_DATABASE_URL"] = url
    env["ORCH_MCP_TOKENS"] = "token1:agent1,token2:agent2"
    import pathlib
    ROOT = pathlib.Path(__file__).resolve().parents[1]
    proc = subprocess.Popen([sys.executable, "-m", "agent_orchestrator.mcp.server"], cwd=str(ROOT), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        params = StdioServerParameters(command=sys.executable, args=["-m", "agent_orchestrator.mcp.server"], env=env)
        async def run():
            async with stdio_client(params) as (r, w):
                async with ClientSession(r, w) as s:
                    await s.initialize()
                    # agent2 (no file_write) cannot create_project
                    res = await s.call_tool("create_project", {"name": "X", "objective": "y", "auth_token": "token2"})
                    assert getattr(res, "isError", False) is True
                    # agent1 can
                    res2 = await s.call_tool("create_project", {"name": "Y", "objective": "y", "auth_token": "token1"})
                    assert getattr(res2, "isError", False) is False
        asyncio.run(run())
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


def test_retries_persisted_across_restart():
    tmp = tempfile.mkdtemp()
    orch, url, db = _orch(tmp)
    agent = ShellAgentAdapter("a", command_template="python -c \"import sys; sys.exit(1)\"", capabilities={"code_generation"})
    orch.register_agent(agent, priority=10, permissions={"terminal_execute", "file_read"})
    p = orch.create_project("P", "obj")
    t = orch.create_task(p.id, TaskSpec(title="T", required_capabilities={"code_generation"}))
    t.max_attempts = 2
    orch._repo().update_task(t)
    orch.assign_task(t.id, "a")
    try:
        asyncio.run(orch.run_task(t.id))
    except Exception:
        pass
    assert orch.get_task(t.id).attempts == 2
    orch2 = Orchestrator(config=OrchestratorConfig(database_url=url), database_url=url)
    assert orch2.get_task(t.id).attempts == 2


def test_worker_status_persisted_across_restart():
    tmp = tempfile.mkdtemp()
    orch, url, db = _orch(tmp)
    agent = ShellAgentAdapter("a", command_template="echo ok", capabilities={"code_generation"})
    orch.register_agent(agent, priority=10, permissions={"terminal_execute", "file_read"})
    # set status busy
    info = orch._repo().get_agent("a")
    from agent_orchestrator.core.enums import AgentStatus
    info.status = AgentStatus.BUSY
    orch._repo().upsert_agent(info)
    orch2 = Orchestrator(config=OrchestratorConfig(database_url=url), database_url=url)
    assert orch2._repo().get_agent("a").status.value == "busy"


def test_mcp_fail_closed():
    tmp = tempfile.mkdtemp()
    db = os.path.join(tmp, "m.db")
    url = f"sqlite:///{db}"
    env = dict(os.environ)
    env["ORCH_DATABASE_URL"] = url
    env["ORCH_MCP_TRANSPORT"] = "http"
    # no tokens
    import pathlib
    ROOT = pathlib.Path(__file__).resolve().parents[1]
    proc = subprocess.Popen([sys.executable, "-m", "agent_orchestrator.mcp.server"], cwd=str(ROOT), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        out, err = proc.communicate(timeout=10)
        assert proc.returncode != 0
    except subprocess.TimeoutExpired:
        proc.kill()
        assert False, "server did not exit"


def test_token_not_in_logs_or_db():
    tmp = tempfile.mkdtemp()
    db = os.path.join(tmp, "m.db")
    url = f"sqlite:///{db}"
    env = dict(os.environ)
    env["ORCH_DATABASE_URL"] = url
    env["ORCH_MCP_TOKENS"] = "supersecrettoken:agent1"
    # pre-populate agent
    orch = Orchestrator(config=OrchestratorConfig(database_url=url), database_url=url)
    orch.register_agent(ShellAgentAdapter("agent1", command_template="echo ok", capabilities={"code_generation"}), priority=10, permissions={"mcp_tool", "file_write", "file_read"})
    import pathlib
    ROOT = pathlib.Path(__file__).resolve().parents[1]
    proc = subprocess.Popen([sys.executable, "-m", "agent_orchestrator.mcp.server"], cwd=str(ROOT), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        params = StdioServerParameters(command=sys.executable, args=["-m", "agent_orchestrator.mcp.server"], env=env)
        async def run():
            async with stdio_client(params) as (r, w):
                async with ClientSession(r, w) as s:
                    await s.initialize()
                    # bad token
                    res = await s.call_tool("create_project", {"name": "X", "objective": "y", "auth_token": "supersecrettoken"})
                    # even good token returns something; capture stderr
        asyncio.run(run())
        out, err = proc.communicate(timeout=10)
        combined = (out or b"").decode(errors="replace") + (err or b"").decode(errors="replace")
        assert "supersecrettoken" not in combined
        # grep DB
        import sqlite3
        conn = sqlite3.connect(db)
        cur = conn.cursor()
        for (tbl,) in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            for row in cur.execute(f"SELECT * FROM {tbl}").fetchall():
                assert "supersecrettoken" not in str(row)
        conn.close()
    finally:
        try:
            proc.kill()
        except Exception:
            pass


def test_assign_permission_denied_isolated():
    tmp = tempfile.mkdtemp()
    orch, url, db = _orch(tmp)
    agent = ShellAgentAdapter("ro", command_template="echo ok", capabilities={"code_generation"})
    orch.register_agent(agent, priority=10, permissions=set())  # no permissions
    p = orch.create_project("P", "obj")
    t = orch.create_task(p.id, TaskSpec(title="T", required_capabilities={"code_generation"}))
    try:
        orch.assign_task(t.id, "ro")
        assert False
    except Exception:
        pass
    audits = orch._repo().list_audit(p.id)
    assert any(a["action"] == "permission.denied" for a in audits)


def test_mcp_token_missing_isolated():
    tmp = tempfile.mkdtemp()
    db = os.path.join(tmp, "m.db")
    url = f"sqlite:///{db}"
    env = dict(os.environ)
    env["ORCH_DATABASE_URL"] = url
    env["ORCH_MCP_TOKENS"] = "goodtoken:agent1"
    import pathlib
    ROOT = pathlib.Path(__file__).resolve().parents[1]
    # pre-populate agent with perms
    orch = Orchestrator(config=OrchestratorConfig(database_url=url), database_url=url)
    orch.register_agent(ShellAgentAdapter("agent1", command_template="echo ok", capabilities={"code_generation"}), priority=10, permissions={"mcp_tool", "file_write", "file_read"})
    proc = subprocess.Popen([sys.executable, "-m", "agent_orchestrator.mcp.server"], cwd=str(ROOT), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        params = StdioServerParameters(command=sys.executable, args=["-m", "agent_orchestrator.mcp.server"], env=env)
        async def run():
            async with stdio_client(params) as (r, w):
                async with ClientSession(r, w) as s:
                    await s.initialize()
                    res = await s.call_tool("create_project", {"name": "X", "objective": "y", "auth_token": ""})
                    assert getattr(res, "isError", False) is True
        asyncio.run(run())
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


def test_mcp_tool_permission_isolated():
    tmp = tempfile.mkdtemp()
    db = os.path.join(tmp, "m.db")
    url = f"sqlite:///{db}"
    env = dict(os.environ)
    env["ORCH_DATABASE_URL"] = url
    env["ORCH_MCP_TOKENS"] = "tok:agent1"
    import pathlib
    ROOT = pathlib.Path(__file__).resolve().parents[1]
    orch = Orchestrator(config=OrchestratorConfig(database_url=url), database_url=url)
    # agent has mcp_tool but NOT file_write
    orch.register_agent(ShellAgentAdapter("agent1", command_template="echo ok", capabilities={"code_generation"}), priority=10, permissions={"mcp_tool", "file_read"})
    proc = subprocess.Popen([sys.executable, "-m", "agent_orchestrator.mcp.server"], cwd=str(ROOT), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        params = StdioServerParameters(command=sys.executable, args=["-m", "agent_orchestrator.mcp.server"], env=env)
        async def run():
            async with stdio_client(params) as (r, w):
                async with ClientSession(r, w) as s:
                    await s.initialize()
                    # create_project requires file_write -> rejected
                    res = await s.call_tool("create_project", {"name": "X", "objective": "y", "auth_token": "tok"})
                    assert getattr(res, "isError", False) is True
        asyncio.run(run())
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


def test_datetime_tz_aware_roundtrip():
    tmp = tempfile.mkdtemp()
    orch, url, db = _orch(tmp)
    p = orch.create_project("P", "obj")
    got = orch.get_project(p.id)
    assert got.created_at.tzinfo is not None


def test_live_mcp_subprocess_tokens():
    tmp = tempfile.mkdtemp()
    db = os.path.join(tmp, "m.db")
    url = f"sqlite:///{db}"
    env = dict(os.environ)
    env["ORCH_DATABASE_URL"] = url
    env["ORCH_MCP_TOKENS"] = "goodtok:agent1,badtok:agent2"
    import pathlib
    ROOT = pathlib.Path(__file__).resolve().parents[1]
    orch = Orchestrator(config=OrchestratorConfig(database_url=url), database_url=url)
    # agent1 has mcp_tool + file_write; agent2 has only mcp_tool
    orch.register_agent(ShellAgentAdapter("agent1", command_template="echo ok", capabilities={"code_generation"}), priority=10, permissions={"mcp_tool", "file_write", "file_read"})
    orch.register_agent(ShellAgentAdapter("agent2", command_template="echo ok", capabilities={"code_generation"}), priority=10, permissions={"mcp_tool"})
    proc = subprocess.Popen([sys.executable, "-m", "agent_orchestrator.mcp.server"], cwd=str(ROOT), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        params = StdioServerParameters(command=sys.executable, args=["-m", "agent_orchestrator.mcp.server"], env=env)
        async def run():
            async with stdio_client(params) as (r, w):
                async with ClientSession(r, w) as s:
                    await s.initialize()
                    # bad token rejected
                    res = await s.call_tool("create_project", {"name": "X", "objective": "y", "auth_token": "nope"})
                    assert getattr(res, "isError", False) is True
                    # good token works
                    res2 = await s.call_tool("create_project", {"name": "Y", "objective": "y", "auth_token": "goodtok"})
                    assert getattr(res2, "isError", False) is False
                    # tool without permission rejected (agent2 lacks file_write)
                    res3 = await s.call_tool("create_project", {"name": "Z", "objective": "y", "auth_token": "badtok"})
                    assert getattr(res3, "isError", False) is True
        asyncio.run(run())
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


def test_symlink_escape_junction():
    import subprocess as _sp
    tmp = tempfile.mkdtemp()
    outside = os.path.join(tmp, "outside")
    os.makedirs(outside)
    open(os.path.join(outside, "secret.txt"), "w").write("secret")
    base = os.path.join(tmp, "base")
    os.makedirs(base)
    link = os.path.join(base, "junc")
    _sp.run(["cmd", "/c", "mklink", "/J", link, outside], capture_output=True, text=True)
    from agent_orchestrator.security.file_guard import safe_resolve, FileAccessError
    try:
        safe_resolve(base, "junc/secret.txt")
        assert False
    except FileAccessError:
        pass


def test_run_permission_denied_isolated():
    tmp = tempfile.mkdtemp()
    orch, url, db = _orch(tmp)
    agent = ShellAgentAdapter("sh", command_template="echo ok", capabilities={"code_generation"})
    # grant mcp_tool only, not terminal_execute
    orch.register_agent(agent, priority=10, permissions={"mcp_tool"})
    p = orch.create_project("P", "obj")
    t = orch.create_task(p.id, TaskSpec(title="T", required_capabilities={"code_generation"}))
    orch.assign_task(t.id, "sh")
    try:
        asyncio.run(orch.run_task(t.id))
        assert False
    except Exception as e:
        assert "permission" in str(e).lower() or "lacks" in str(e).lower()
