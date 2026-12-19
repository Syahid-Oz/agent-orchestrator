import os
import tempfile

from agent_orchestrator.security.permissions import Permission, PermissionRegistry
from agent_orchestrator.security.file_guard import safe_resolve, FileAccessError, read_file, write_file
from agent_orchestrator.security.shell import safe_run, validate_command, ShellSecurityError, parse_command_string
from agent_orchestrator.security.mcp_auth import MCPAuthenticator, MCPAuthError
from agent_orchestrator.reliability.retry import RetryPolicy, run_with_retry
from agent_orchestrator.reliability.heartbeat import HeartbeatTracker
from agent_orchestrator.reliability.cancellation import CancellationRegistry
from agent_orchestrator.review.policy import ReviewPolicy, ReviewMode


def test_permissions_enforcement():
    reg = PermissionRegistry()
    reg.grant("a1", {Permission.FILE_READ}, allowed_paths={"/tmp/proj"})
    p = reg.get("a1")
    assert p.has(Permission.FILE_READ)
    assert not p.has(Permission.TERMINAL_EXECUTE)
    try:
        p.require(Permission.TERMINAL_EXECUTE)
        assert False
    except PermissionError:
        pass


def test_permission_path_scope():
    reg = PermissionRegistry()
    reg.grant("a1", {Permission.FILE_READ}, allowed_paths={"/tmp/proj"})
    p = reg.get("a1")
    assert p.can_access_path("/tmp/proj/file.txt")
    assert not p.can_access_path("/etc/passwd")


def test_file_guard_traversal():
    d = tempfile.mkdtemp()
    open(os.path.join(d, "ok.txt"), "w").write("hi")
    p = safe_resolve(d, "ok.txt")
    assert p.name == "ok.txt"
    for bad in ["../secret.txt", "/etc/passwd", "sub/../../x"]:
        try:
            safe_resolve(d, bad)
            assert False, f"should reject {bad}"
        except FileAccessError:
            pass


def test_file_guard_sensitive():
    d = tempfile.mkdtemp()
    try:
        safe_resolve(d, ".env")
        assert False
    except FileAccessError:
        pass


def test_shell_no_injection():
    d = tempfile.mkdtemp()
    # command injection attempt should be blocked by argv validation / no shell
    try:
        validate_command(["echo", "hi; rm -rf /"])
        # semicolon inside arg is forbidden
        assert False
    except ShellSecurityError:
        pass
    # safe command works
    res = safe_run(["python", "-c", "print(42)"], cwd=d, allowed_executables={"python"}, timeout=10)
    assert res["returncode"] == 0
    assert "42" in res["stdout"]


def test_shell_timeout():
    d = tempfile.mkdtemp()
    script = os.path.join(d, "sleep.py")
    with open(script, "w") as f:
        f.write("import time\ntime.sleep(5)\n")
    try:
        safe_run(["python", script], cwd=d, allowed_executables={"python"}, timeout=1)
        assert False
    except TimeoutError:
        pass


def test_shell_disallowed_exe():
    d = tempfile.mkdtemp()
    try:
        safe_run(["rm", "-rf", "/"], cwd=d, allowed_executables={"python"})
        assert False
    except ShellSecurityError:
        pass


def test_mcp_auth():
    auth = MCPAuthenticator(tokens={"secrettoken": "agent1"})
    assert auth.authenticate("secrettoken") == "agent1"
    try:
        auth.authenticate("wrong")
        assert False
    except MCPAuthError:
        pass
    from agent_orchestrator.security.permissions import PermissionRegistry
    perms = PermissionRegistry()
    perms.grant("agent1", set())  # no mcp tool
    try:
        auth.authorize_tool("agent1", "create_project", perms)
        assert False
    except MCPAuthError:
        pass


def test_retry_backoff():
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise ValueError("boom")
        return "ok"

    policy = RetryPolicy(max_attempts=3, base_delay=0.01, multiplier=2.0)
    assert run_with_retry(flaky, policy) == "ok"
    assert calls["n"] == 3
    # delay calc
    assert policy.delay_for(1) == 0.01
    assert policy.delay_for(2) == 0.02


def test_heartbeat_stale():
    ht = HeartbeatTracker(stale_after=1.0)
    ht.beat("w1")
    assert not ht.is_stale("w1", now=ht.last_beat("w1") + 0.5)
    assert ht.is_stale("w1", now=ht.last_beat("w1") + 2.0)
    assert "w1" in ht.stale_workers(now=ht.last_beat("w1") + 2.0)


def test_cancellation():
    c = CancellationRegistry()
    assert not c.is_cancelled("t1")
    c.cancel("t1")
    assert c.is_cancelled("t1")
    c.clear("t1")
    assert not c.is_cancelled("t1")


def test_review_policy_self_approval():
    pol = ReviewPolicy(mode=ReviewMode.INDEPENDENT, max_attempts=2)
    assert pol.requires_review()
    assert pol.requires_independent()
    assert not pol.can_approve("agentA", "agentA")
    assert pol.can_approve("agentB", "agentA")
    assert pol.rejection_allows_reassign(1)
    assert not pol.rejection_allows_reassign(2)


def test_review_policy_none():
    pol = ReviewPolicy(mode=ReviewMode.NONE)
    assert not pol.requires_review()


def test_traversal_explicit_segments_blocked():
    d = tempfile.mkdtemp()
    os.makedirs(os.path.join(d, "a"))
    os.makedirs(os.path.join(d, "b"))
    open(os.path.join(d, "b", "f.txt"), "w").write("hi")
    # resolves inside base but contains explicit .. segment
    try:
        safe_resolve(d, "a/../b/f.txt")
        assert False
    except FileAccessError:
        pass


def test_cwd_restriction():
    d = tempfile.mkdtemp()
    try:
        safe_run(["python", "-c", "print('hi')"], cwd=os.path.join(d, "nope"), allowed_executables={"python"}, timeout=5)
        assert False
    except ShellSecurityError:
        pass


def test_env_filtering():
    d = tempfile.mkdtemp()
    script = os.path.join(d, "env.py")
    with open(script, "w") as f:
        f.write("import os\nprint(os.environ.get('SECRET_X'))\n")
    os.environ["SECRET_X"] = "leaked"
    res = safe_run(["python", script.replace(os.sep, "/")], cwd=d, allowed_executables={"python"}, timeout=10, env_allowlist={"PATH"})
    assert "leaked" not in (res["stdout"] or "")
    assert "None" in (res["stdout"] or "")


def test_metachar_guard_isolated():
    try:
        validate_command(["python", "-c", "print(1); import os"], allowed_executables={"python"})
        assert False
    except ShellSecurityError:
        pass


def test_executable_allowlist_isolated():
    try:
        validate_command(["rm", "-rf", "/"], allowed_executables={"python"})
        assert False
    except ShellSecurityError:
        pass
