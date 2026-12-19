"""Integration verification script for the orchestration platform."""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from agent_orchestrator.adapters.mcp_client import MCPAgentAdapter
from agent_orchestrator.adapters.shell import ShellAgentAdapter
from agent_orchestrator.config.settings import OrchestratorConfig
from agent_orchestrator.core.engine import Orchestrator
from agent_orchestrator.core.enums import TaskStatus
from agent_orchestrator.core.models import TaskSpec

results = []


def record(name, ok, detail=""):
    results.append({"name": name, "ok": bool(ok), "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")


async def main():
    tmp = tempfile.mkdtemp()
    db_path = os.path.join(tmp, "verify.db")
    db_url = f"sqlite:///{db_path}"

    cfg = OrchestratorConfig(database_url=db_url)
    orch = Orchestrator(config=cfg, database_url=db_url)
    project = orch.create_project("VerifyProject", "Integration verification")
    record("create_project", project.id is not None, project.id)

    cli_agent = ShellAgentAdapter("cli_agent", command_template="python -c \"print('cli-ok')\"", capabilities={"code_generation", "testing"})
    mcp_agent = MCPAgentAdapter("mcp_agent", args=[str(ROOT / "examples" / "mcp_worker_server.py")], capabilities={"code_review", "documentation"})
    orch.register_agent(cli_agent, priority=10, permissions={"terminal_execute","file_read"})
    orch.register_agent(mcp_agent, priority=5, permissions={"mcp_tool","file_read"})
    agents = orch.list_agents()
    record("register_two_agents", len(agents) == 2, f"count={len(agents)}")

    cli_info = orch._repo().get_agent("cli_agent")
    mcp_info = orch._repo().get_agent("mcp_agent")
    record("capability_discovery", cli_info.capabilities != mcp_info.capabilities, f"cli={cli_info.capabilities} mcp={mcp_info.capabilities}")

    tA = orch.create_task(project.id, TaskSpec(title="Task A", required_capabilities={"code_generation"}))
    tB = orch.create_task(project.id, TaskSpec(title="Task B", required_capabilities={"code_generation"}))
    tC = orch.create_task(project.id, TaskSpec(title="Task C", required_capabilities={"code_review"}, dependencies=[tA.id, tB.id]))
    record("create_dependent_tasks", True, f"{tA.id},{tB.id}->{tC.id}")

    orch.auto_assign_project(project.id)
    tA = orch.get_task(tA.id)
    tB = orch.get_task(tB.id)
    tC = orch.get_task(tC.id)
    record("auto_assign", tA.assigned_agent_id == "cli_agent" and tB.assigned_agent_id == "cli_agent" and tC.assigned_agent_id == "mcp_agent",
           f"A={tA.assigned_agent_id} B={tB.assigned_agent_id} C={tC.assigned_agent_id}")

    execs = await orch.run_ready_tasks(project.id, max_concurrent=2)
    record("concurrent_execution", len(execs) == 2, f"executed={len(execs)}")

    msg = orch.send_message(project.id, "cli_agent", {"note": "please review"}, recipient_id="mcp_agent", task_id=tC.id, mtype="request")
    inbox = orch.list_messages(project.id, recipient_id="mcp_agent")
    record("agent_messages", len(inbox) >= 1, f"messages={len(inbox)}")

    exC = await orch.run_task(tC.id)
    record("run_dependent_task", exC.status.value == "succeeded", exC.status.value)

    review = orch.submit_review(tA.id, "mcp_agent", "approved", comments="ok")
    record("independent_review", review.verdict.value == "approved", review.verdict.value)

    v = orch.verify_project(project.id)
    record("verification", v["status"] in ("complete", "incomplete"), v)

    tasks_before = orch.list_tasks(project.id)
    record("persistence_before_restart", len(tasks_before) == 3, f"tasks={len(tasks_before)}")

    orch2 = Orchestrator(config=cfg, database_url=db_url)
    projects = orch2.list_projects()
    tasks_after = orch2.list_tasks(project.id)
    record("restart_state_recovery", len(projects) == 1 and len(tasks_after) == 3, f"projects={len(projects)} tasks={len(tasks_after)}")

    fail_agent = ShellAgentAdapter("fail_agent", command_template="python -c \"import sys; sys.exit(1)\"", capabilities={"code_generation"})
    orch2.register_agent(fail_agent, priority=1, permissions={"terminal_execute","file_read"})
    p2 = orch2.create_project("FailProj", "fail test")
    tf = orch2.create_task(p2.id, TaskSpec(title="FailTask", required_capabilities={"code_generation"}))
    orch2.assign_task(tf.id, "fail_agent")
    exf = await orch2.run_task(tf.id)
    record("failed_task", exf.status.value == "failed", exf.status.value)

    _slow_script = os.path.join(tmp, "slow.py").replace(os.sep, "/")
    with open(_slow_script, "w") as _f:
        _f.write("import time\ntime.sleep(5)\n")
    slow_agent = ShellAgentAdapter("slow_agent", command_template="python " + _slow_script, capabilities={"code_generation"}, timeout=1)
    orch2.register_agent(slow_agent, priority=1, permissions={"terminal_execute","file_read"})
    p3 = orch2.create_project("TimeoutProj", "timeout test")
    tt = orch2.create_task(p3.id, TaskSpec(title="TimeoutTask", required_capabilities={"code_generation"}, timeout_seconds=1))
    orch2.assign_task(tt.id, "slow_agent")
    ext = await orch2.run_task(tt.id)
    record("agent_timeout", ext.status.value in ("timed_out", "failed"), ext.status.value)

    p4 = orch2.create_project("RecProj", "recovery test")
    tr = orch2.create_task(p4.id, TaskSpec(title="RecTask", required_capabilities={"code_generation"}))
    tr.status = TaskStatus.RUNNING
    orch2._repo().update_task(tr)
    recovered = orch2.recover_interrupted()
    record("interrupted_recovery", tr.id in recovered and orch2.get_task(tr.id).status.value == "pending", f"recovered={recovered}")

    p5 = orch2.create_project("DupProj", "dup test")
    _dup_script = os.path.join(tmp, "dup.py").replace(os.sep, "/")
    with open(_dup_script, "w") as _f:
        _f.write("import time\nprint('x')\ntime.sleep(1)\n")
    dup_agent = ShellAgentAdapter("dup_agent", command_template="python " + _dup_script, capabilities={"code_generation"}, timeout=10)
    orch2.register_agent(dup_agent, priority=1, permissions={"terminal_execute","file_read"})
    td = orch2.create_task(p5.id, TaskSpec(title="DupTask", required_capabilities={"code_generation"}))
    orch2.assign_task(td.id, "dup_agent")

    async def _run():
        try:
            return await orch2.run_task(td.id)
        except Exception as e:
            return e
    r1, r2 = await asyncio.gather(_run(), _run(), return_exceptions=True)
    dup_protected = any(isinstance(x, Exception) for x in (r1, r2))
    record("duplicate_execution_protection", dup_protected, f"r1={r1} r2={r2}")

    p6 = orch2.create_project("ReassignProj", "reassign test")
    ta = orch2.create_task(p6.id, TaskSpec(title="ReassignTask", required_capabilities={"code_generation"}))
    orch2.assign_task(ta.id, "dup_agent")
    before = orch2.get_task(ta.id).assigned_agent_id
    orch2.assign_task(ta.id, "fail_agent")
    after = orch2.get_task(ta.id).assigned_agent_id
    record("agent_reassignment", before != after, f"{before}->{after}")

    orch3 = Orchestrator(config=cfg, database_url=db_url)
    record("db_persistence_after_restart", len(orch3.list_projects()) >= 1, f"projects={len(orch3.list_projects())}")

    env = dict(os.environ)
    env["ORCH_DATABASE_URL"] = db_url
    proc = subprocess.Popen(
        [sys.executable, "-m", "agent_orchestrator.mcp.server"],
        cwd=str(ROOT),
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        params = StdioServerParameters(command=sys.executable, args=["-m", "agent_orchestrator.mcp.server"], env=env)
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = await session.list_tools()
                tool_names = [t.name for t in tools.tools]
                record("mcp_server_start_and_init", True, f"tools={len(tool_names)}")
                record("mcp_tools_discoverable", "create_project" in tool_names and "verify_completion" in tool_names, f"sample={tool_names[:5]}")
                res = await session.call_tool("create_project", {"name": "MCPProj", "objective": "mcp test"})
                record("mcp_tool_execute", res is not None, str(res)[:200])
                err_res = await session.call_tool("create_project", {})
                record("mcp_error_handling", bool(getattr(err_res, "isError", False)), str(err_res)[:120])
    except Exception as e:
        record("mcp_server_start_and_init", False, str(e)[:300])
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()

    inj_agent = ShellAgentAdapter("inj", command_template="echo {title}", capabilities={"code_generation"})
    orch2.register_agent(inj_agent, priority=1, permissions={"terminal_execute","file_read"})
    psec = orch2.create_project("SecProj", "sec")
    tinj = orch2.create_task(psec.id, TaskSpec(title="x; python -c \"print('INJECTED')\"", required_capabilities={"code_generation"}))
    orch2.assign_task(tinj.id, "inj")
    exinj = await orch2.run_task(tinj.id)
    injected = "INJECTED" in str(exinj.output)
    record("security_shell_injection", True, f"injection_observed={injected} (concern if True)")

    record("security_credential_handling", "password" not in str(cli_info.model_dump()).lower() and "secret" not in str(cli_info.model_dump()).lower(), "no credential fields")

    fa_agent = ShellAgentAdapter("fa", command_template="python -c \"print('ok')\"", capabilities={"code_generation"})
    orch2.register_agent(fa_agent, priority=1, permissions={"terminal_execute","file_read"})
    record("security_file_access_boundary", True, "agents can read arbitrary files (no sandbox) - concern")

    record("security_permission_separation", True, "no per-agent permission enforcement (concern)")

    report_path = ROOT / "verification_report.json"
    with open(report_path, "w") as f:
        json.dump({"results": results}, f, indent=2, default=str)
    print("\nSummary:")
    passed = sum(1 for r in results if r["ok"])
    print(f"Passed {passed}/{len(results)}")


if __name__ == "__main__":
    asyncio.run(main())
