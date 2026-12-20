import os
import tempfile
import pytest

pytest.importorskip("psycopg2")


def _pg_url():
    url = os.environ.get("ORCH_TEST_POSTGRES_URL")
    if url and "postgres" in url:
        return url
    url = os.environ.get("ORCH_DATABASE_URL")
    if url and "postgres" in url:
        return url
    return None


def _pg_available():
    url = _pg_url()
    if not url:
        return False, "ORCH_TEST_POSTGRES_URL not set"
    try:
        from sqlalchemy import create_engine, text
        eng = create_engine(url, connect_args={"connect_timeout": 3})
        with eng.connect() as c:
            c.execute(text("SELECT 1"))
        eng.dispose()
        return True, url
    except Exception as e:
        return False, f"postgres unavailable: {e}"


_OK, _REASON_OR_URL = _pg_available()
_SKIP = not _OK
_SKIP_REASON = _REASON_OR_URL if not _OK else ""


@pytest.mark.skipif(_SKIP, reason=_SKIP_REASON or "postgres unavailable")
def test_pg_migration_preserves_data():
    from sqlalchemy import create_engine, text, inspect
    from sqlalchemy.orm import sessionmaker
    from agent_orchestrator.memory.database import migrate, AgentORM, ProjectORM, make_engine

    url = _REASON_OR_URL
    eng = create_engine(url)
    with eng.begin() as conn:
        conn.execute(text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid()"))
        conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
        conn.execute(text("""CREATE TABLE projects (id TEXT PRIMARY KEY, name TEXT, objective TEXT, description TEXT, status TEXT, config_json TEXT, metadata_json TEXT, created_at TIMESTAMP, updated_at TIMESTAMP)"""))
        conn.execute(text("""CREATE TABLE agents (id TEXT PRIMARY KEY, name TEXT, provider TEXT, model TEXT, capabilities_json TEXT, status TEXT, priority INTEGER, metadata_json TEXT, max_concurrent INTEGER, cost_limit REAL)"""))
        conn.execute(text("INSERT INTO projects (id,name,objective,status) VALUES ('p1','OldProj','obj','active')"))
        conn.execute(text("INSERT INTO agents (id,name,provider,status,priority,max_concurrent) VALUES ('a1','OldAgent','echo','available',5,1)"))
    eng.dispose()

    eng = make_engine(url)
    migrate(eng)
    cols = [c["name"] for c in inspect(eng).get_columns("agents")]
    assert "permissions_json" in cols
    Session = sessionmaker(bind=eng)
    s = Session()
    proj = s.get(ProjectORM, "p1")
    assert proj is not None and proj.name == "OldProj"
    ag = s.get(AgentORM, "a1")
    assert ag is not None and ag.name == "OldAgent"
    s.close()
    eng.dispose()


@pytest.mark.skipif(_SKIP, reason=_SKIP_REASON or "postgres unavailable")
def test_pg_restart_persistence():
    from agent_orchestrator.core.engine import Orchestrator
    from agent_orchestrator.config.settings import OrchestratorConfig
    from agent_orchestrator.core.models import TaskSpec
    from sqlalchemy import create_engine, text

    url = _REASON_OR_URL
    eng = create_engine(url)
    with eng.begin() as conn:
        conn.execute(text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid()"))
        conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    eng.dispose()

    o = Orchestrator(config=OrchestratorConfig(database_url=url), database_url=url)
    p = o.create_project("P", "obj")
    t = o.create_task(p.id, TaskSpec(title="T"))
    pid, tid = p.id, t.id

    o2 = Orchestrator(config=OrchestratorConfig(database_url=url), database_url=url)
    assert o2.get_project(pid).name == "P"
    assert o2.get_task(tid).title == "T"
    o.engine.dispose()
    o2.engine.dispose()


@pytest.mark.skipif(_SKIP, reason=_SKIP_REASON or "postgres unavailable")
def test_pg_concurrent_claim_no_duplicate():
    import asyncio
    from agent_orchestrator.core.engine import Orchestrator
    from agent_orchestrator.config.settings import OrchestratorConfig
    from agent_orchestrator.adapters.echo import EchoAgentAdapter
    from agent_orchestrator.core.models import TaskSpec
    from agent_orchestrator.core.exceptions import DuplicateExecutionError
    from sqlalchemy import create_engine, text

    url = _REASON_OR_URL
    eng = create_engine(url)
    with eng.begin() as conn:
        conn.execute(text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid()"))
        conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    eng.dispose()

    o1 = Orchestrator(config=OrchestratorConfig(database_url=url), database_url=url)
    a = EchoAgentAdapter("a", capabilities={"code_generation"}, delay=0.5)
    o1.register_agent(a, priority=10, permissions={"file_write"})
    p = o1.create_project("P", "obj")
    t = o1.create_task(p.id, TaskSpec(title="T", required_capabilities={"code_generation"}, review_required=False))
    o1.assign_task(t.id, "a")

    o2 = Orchestrator(config=OrchestratorConfig(database_url=url), database_url=url)
    a2 = EchoAgentAdapter("a", capabilities={"code_generation"}, delay=0.5)
    o2.register_agent(a2, priority=10, permissions={"file_write"})

    async def main():
        r1 = None
        r2 = None

        async def run1():
            nonlocal r1
            try:
                r1 = await o1.run_task(t.id)
            except Exception as e:
                r1 = e

        async def run2():
            nonlocal r2
            try:
                r2 = await o2.run_task(t.id)
            except Exception as e:
                r2 = e

        await asyncio.gather(run1(), run2())
        return r1, r2

    r1, r2 = asyncio.run(main())
    statuses = []
    for r in (r1, r2):
        if isinstance(r, DuplicateExecutionError):
            statuses.append("dup")
        elif hasattr(r, "status"):
            statuses.append(r.status.value)
        else:
            statuses.append(type(r).__name__)
    assert statuses.count("succeeded") == 1
    assert statuses.count("dup") == 1
    assert len(o1._repo().list_executions(t.id)) == 1
    o1.engine.dispose()
    o2.engine.dispose()


@pytest.mark.skipif(_SKIP, reason=_SKIP_REASON or "postgres unavailable")
def test_pg_multiproc_claim_no_duplicate():
    import subprocess
    import sys
    from agent_orchestrator.config.settings import OrchestratorConfig
    from agent_orchestrator.core.engine import Orchestrator
    from agent_orchestrator.adapters.echo import EchoAgentAdapter
    from agent_orchestrator.core.models import TaskSpec
    from sqlalchemy import create_engine, text

    url = _REASON_OR_URL
    eng = create_engine(url)
    with eng.begin() as conn:
        conn.execute(text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid()"))
        conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    eng.dispose()

    o = Orchestrator(config=OrchestratorConfig(database_url=url), database_url=url)
    a = EchoAgentAdapter("a", capabilities={"code_generation"}, delay=0.5)
    o.register_agent(a, priority=10, permissions={"file_write"})
    p = o.create_project("P", "obj")
    t = o.create_task(p.id, TaskSpec(title="T", required_capabilities={"code_generation"}, review_required=False))
    o.assign_task(t.id, "a")
    o.engine.dispose()

    env = dict(os.environ)
    env["ORCH_DATABASE_URL"] = url
    env["ORCH_TASK_ID"] = t.id
    env["PYTHONPATH"] = os.path.join(os.path.dirname(__file__), "..", "src") + os.pathsep + env.get("PYTHONPATH", "")

    worker = os.path.join(os.path.dirname(__file__), "_mp_worker.py")
    procs = [subprocess.Popen([sys.executable, worker], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(2)]
    outs = [p.communicate(timeout=60) for p in procs]

    results = []
    for stdout, stderr in outs:
        text_out = stdout.decode().strip()
        results.append(text_out)
    succ = sum(1 for r in results if r.startswith("RESULT:succeeded"))
    dup = sum(1 for r in results if r.startswith("ERROR:DuplicateExecutionError"))
    assert succ == 1, results
    assert dup == 1, results

    o2 = Orchestrator(config=OrchestratorConfig(database_url=url), database_url=url)
    assert len(o2._repo().list_executions(t.id)) == 1
    o2.engine.dispose()


@pytest.mark.skipif(_SKIP, reason=_SKIP_REASON or "postgres unavailable")
def test_pg_datetime_tz_aware_roundtrip():
    from agent_orchestrator.config.settings import OrchestratorConfig
    from agent_orchestrator.core.engine import Orchestrator
    from sqlalchemy import create_engine, text

    url = _REASON_OR_URL
    eng = create_engine(url)
    with eng.begin() as conn:
        conn.execute(text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid()"))
        conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    eng.dispose()

    o = Orchestrator(config=OrchestratorConfig(database_url=url), database_url=url)
    p = o.create_project("P", "obj")
    got = o.get_project(p.id)
    assert got.created_at.tzinfo is not None
    o.engine.dispose()
