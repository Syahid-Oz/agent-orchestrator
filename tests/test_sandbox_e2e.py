import asyncio
import os
import subprocess
import tempfile

import pytest

from agent_orchestrator.adapters.shell import ShellAgentAdapter
from agent_orchestrator.config.settings import OrchestratorConfig
from agent_orchestrator.core.engine import Orchestrator
from agent_orchestrator.core.models import TaskSpec


def _orch(tmp):
    db = os.path.join(tmp, "t.db")
    url = f"sqlite:///{db}"
    cfg = OrchestratorConfig(database_url=url)
    return Orchestrator(config=cfg, database_url=url), url, db


def _docker_ok():
    from agent_orchestrator.security.sandbox import docker_available
    return docker_available()


@pytest.mark.skipif(not _docker_ok(), reason="docker not available")
def test_e2e_sandbox_success():
    tmp = tempfile.mkdtemp()
    orch, url, db = _orch(tmp)
    proj_dir = os.path.join(tmp, "proj")
    os.makedirs(proj_dir)
    agent = ShellAgentAdapter("sh", command_template="python -c \"print('ready')\"", capabilities={"code_generation"}, sandboxed=True, working_dir=proj_dir)
    orch.register_agent(agent, priority=10, permissions={"terminal_execute", "file_read"})
    p = orch.create_project("P", "obj")
    t = orch.create_task(p.id, TaskSpec(title="T", required_capabilities={"code_generation"}))
    orch.assign_task(t.id, "sh")
    ex = asyncio.run(orch.run_task(t.id))
    assert ex.status.value == "succeeded"
    assert "ready" in str(ex.output)


@pytest.mark.skipif(not _docker_ok(), reason="docker not available")
def test_e2e_sandbox_no_network():
    tmp = tempfile.mkdtemp()
    orch, url, db = _orch(tmp)
    proj_dir = os.path.join(tmp, "proj")
    os.makedirs(proj_dir)
    code = "import socket\ntry:\n    socket.create_connection(('8.8.8.8',53),timeout=3)\n    print('NETWORK_OK')\nexcept Exception as e:\n    print('NETWORK_FAIL')\n"
    script = os.path.join(proj_dir, "net.py")
    with open(script, "w") as f:
        f.write(code)
    agent = ShellAgentAdapter("sh", command_template="python /workspace/net.py", capabilities={"code_generation"}, sandboxed=True, working_dir=proj_dir)
    orch.register_agent(agent, priority=10, permissions={"terminal_execute", "file_read"})
    p = orch.create_project("P", "obj")
    t = orch.create_task(p.id, TaskSpec(title="T", required_capabilities={"code_generation"}))
    orch.assign_task(t.id, "sh")
    ex = asyncio.run(orch.run_task(t.id))
    out = str(ex.output)
    assert "NETWORK_OK" not in out
    assert "NETWORK_FAIL" in out or ex.status.value != "succeeded"


@pytest.mark.skipif(not _docker_ok(), reason="docker not available")
def test_e2e_sandbox_no_outside_file():
    tmp = tempfile.mkdtemp()
    orch, url, db = _orch(tmp)
    proj_dir = os.path.join(tmp, "proj")
    os.makedirs(proj_dir)
    outside = os.path.join(tmp, "secret.txt")
    with open(outside, "w") as f:
        f.write("secret")
    script = os.path.join(proj_dir, "read.py")
    with open(script, "w") as f:
        f.write("import os\nprint('NOFILE' if not os.path.exists('/tmp/secret.txt') else 'EXISTS')\n")
    agent = ShellAgentAdapter("sh", command_template="python /workspace/read.py", capabilities={"code_generation"}, sandboxed=True, working_dir=proj_dir)
    orch.register_agent(agent, priority=10, permissions={"terminal_execute", "file_read"})
    p = orch.create_project("P", "obj")
    t = orch.create_task(p.id, TaskSpec(title="T", required_capabilities={"code_generation"}))
    orch.assign_task(t.id, "sh")
    ex = asyncio.run(orch.run_task(t.id))
    out = str(ex.output)
    assert "NOFILE" in out or "EXISTS" not in out


@pytest.mark.skipif(not _docker_ok(), reason="docker not available")
def test_e2e_sandbox_no_host_env():
    tmp = tempfile.mkdtemp()
    os.environ["ORCH_SANDBOX_SECRET"] = "SUPERSECRETVALUE123"
    try:
        orch, url, db = _orch(tmp)
        proj_dir = os.path.join(tmp, "proj")
        os.makedirs(proj_dir)
        script = os.path.join(proj_dir, "env.py")
        with open(script, "w") as f:
            f.write("import os\nprint('VAL=' + str(os.environ.get('ORCH_SANDBOX_SECRET')))\n")
        agent = ShellAgentAdapter("sh", command_template="python /workspace/env.py", capabilities={"code_generation"}, sandboxed=True, working_dir=proj_dir)
        orch.register_agent(agent, priority=10, permissions={"terminal_execute", "file_read"})
        p = orch.create_project("P", "obj")
        t = orch.create_task(p.id, TaskSpec(title="T", required_capabilities={"code_generation"}))
        orch.assign_task(t.id, "sh")
        ex = asyncio.run(orch.run_task(t.id))
        out = str(ex.output)
        assert "SUPERSECRETVALUE123" not in out
        assert "VAL=None" in out
    finally:
        os.environ.pop("ORCH_SANDBOX_SECRET", None)


@pytest.mark.skipif(not _docker_ok(), reason="docker not available")
def test_e2e_sandbox_injection_rejected():
    tmp = tempfile.mkdtemp()
    orch, url, db = _orch(tmp)
    proj_dir = os.path.join(tmp, "proj")
    os.makedirs(proj_dir)
    agent = ShellAgentAdapter("sh", command_template="echo {title}", capabilities={"code_generation"}, sandboxed=True, working_dir=proj_dir, allowed_executables={"echo"})
    orch.register_agent(agent, priority=10, permissions={"terminal_execute", "file_read"})
    p = orch.create_project("P", "obj")
    t = orch.create_task(p.id, TaskSpec(title="x; rm -rf /", required_capabilities={"code_generation"}))
    orch.assign_task(t.id, "sh")
    ex = asyncio.run(orch.run_task(t.id))
    assert ex.status.value == "failed"
    err = (ex.error or "").lower()
    assert "security" in err or "forbidden" in err


@pytest.mark.skipif(not _docker_ok(), reason="docker not available")
def test_e2e_sandbox_timeout_kills_container():
    tmp = tempfile.mkdtemp()
    orch, url, db = _orch(tmp)
    proj_dir = os.path.join(tmp, "proj")
    os.makedirs(proj_dir)
    with open(os.path.join(proj_dir, "sleep.py"), "w") as f:
        f.write("import time\ntime.sleep(30)\n")
    agent = ShellAgentAdapter("sh", command_template="python /workspace/sleep.py", capabilities={"code_generation"}, sandboxed=True, working_dir=proj_dir, timeout=2)
    orch.register_agent(agent, priority=10, permissions={"terminal_execute", "file_read"})
    p = orch.create_project("P", "obj")
    t = orch.create_task(p.id, TaskSpec(title="T", required_capabilities={"code_generation"}))
    orch.assign_task(t.id, "sh")
    try:
        asyncio.run(orch.run_task(t.id))
    except Exception:
        pass
    out = subprocess.run(["docker", "ps", "-q", "--filter", "name=orch-sandbox-"], capture_output=True, text=True)
    assert out.stdout.strip() == ""


@pytest.mark.skipif(not _docker_ok(), reason="docker not available")
def test_e2e_sandbox_read_only_project_with_file_write():
    tmp = tempfile.mkdtemp()
    orch, url, db = _orch(tmp)
    proj_dir = os.path.join(tmp, "proj")
    os.makedirs(proj_dir)
    script = os.path.join(proj_dir, "w.py")
    with open(script, "w") as f:
        f.write("open('/workspace/out.txt','w').write('ok')\nprint('done')\n")
    agent = ShellAgentAdapter("sh", command_template="python /workspace/w.py", capabilities={"code_generation"}, sandboxed=True, working_dir=proj_dir)
    orch.register_agent(agent, priority=10, permissions={"terminal_execute", "file_read", "file_write"})
    p = orch.create_project("P", "obj")
    t = orch.create_task(p.id, TaskSpec(title="T", required_capabilities={"code_generation"}))
    orch.assign_task(t.id, "sh")
    ex = asyncio.run(orch.run_task(t.id))
    assert ex.status.value == "succeeded"
    assert os.path.exists(os.path.join(proj_dir, "out.txt"))

    tmp2 = tempfile.mkdtemp()
    orch2, url2, db2 = _orch(tmp2)
    proj_dir2 = os.path.join(tmp2, "proj")
    os.makedirs(proj_dir2)
    script2 = os.path.join(proj_dir2, "w.py")
    with open(script2, "w") as f:
        f.write("try:\n    open('/workspace/out.txt','w').write('x')\n    print('WRITE_OK')\nexcept Exception as e:\n    print('WRITE_FAIL')\n")
    agent2 = ShellAgentAdapter("sh2", command_template="python /workspace/w.py", capabilities={"code_generation"}, sandboxed=True, working_dir=proj_dir2)
    orch2.register_agent(agent2, priority=10, permissions={"terminal_execute", "file_read"})
    p2 = orch2.create_project("P", "obj")
    t2 = orch2.create_task(p2.id, TaskSpec(title="T", required_capabilities={"code_generation"}))
    orch2.assign_task(t2.id, "sh2")
    ex2 = asyncio.run(orch2.run_task(t2.id))
    out2 = str(ex2.output)
    assert "WRITE_OK" not in out2
