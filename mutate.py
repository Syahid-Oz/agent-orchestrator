import subprocess, sys, os

ROOT = os.path.dirname(os.path.abspath(__file__))

def run_tests(tests):
    cmd = [sys.executable, "-m", "pytest"] + tests + ["-q", "-p", "no:cacheprovider"]
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    # count failures
    out = r.stdout + r.stderr
    failed = "failed" in out.lower()
    # extract summary line
    summary = ""
    for line in out.splitlines():
        if "passed" in line or "failed" in line or "error" in line:
            summary = line.strip()
    return r.returncode, summary

mutations = [
    ("safe_run metachar block", "src/agent_orchestrator/security/shell.py",
     '''        for ch in forbidden:\n            if ch in part:\n                raise ShellSecurityError(f"forbidden character {ch!r} in argument")''',
     '''        pass''',
     ["tests/test_security_reliability.py::test_shell_no_injection", "tests/test_integration_security.py::test_command_injection_rejected"]),
    ("executable allowlist", "src/agent_orchestrator/security/shell.py",
     '''    if allowed_executables is not None and exe not in allowed_executables:\n        raise ShellSecurityError(f"executable not allowed: {exe}")''',
     '''    pass''',
     ["tests/test_security_reliability.py::test_shell_disallowed_exe", "tests/test_integration_security.py::test_unauthorized_executable_rejected"]),
    ("safe_resolve traversal check", "src/agent_orchestrator/security/file_guard.py",
     '''    if ".." in Path(requested).parts:\n        # even if resolves inside, block explicit traversal segments\n        raise FileAccessError(f"directory traversal not allowed: {requested}")''',
     '''    pass''',
     ["tests/test_security_reliability.py::test_file_guard_traversal", "tests/test_integration_security.py::test_file_guard_blocks"]),
    (".env block", "src/agent_orchestrator/security/file_guard.py",
     '''    if _is_sensitive(candidate):\n        raise FileAccessError(f"sensitive file access blocked: {requested}")''',
     '''    pass''',
     ["tests/test_security_reliability.py::test_file_guard_sensitive", "tests/test_integration_security.py::test_file_guard_blocks"]),
    ("permission check on assign", "src/agent_orchestrator/core/engine.py",
     '''        if not (perms.has(Permission.FILE_READ) or perms.has(Permission.TERMINAL_EXECUTE) or perms.has(Permission.MCP_TOOL) or perms.has(Permission.FILE_WRITE)):\n            self._repo().audit("permission.denied", project_id=task.project_id, details={"task_id": task_id, "agent_id": agent_id, "reason": "no execution permission"})\n            raise CapabilityError("agent lacks execution permission")''',
     '''        pass''',
     ["tests/test_integration_security.py::test_permission_denied_audited"]),
    ("permission check on run", "src/agent_orchestrator/core/engine.py",
     '''        if not perms.has(required):\n            repo.audit("permission.denied", project_id=task.project_id, details={"task_id": task_id, "agent_id": agent_id, "reason": f"missing {required.value}"})\n            task.status = TaskStatus.FAILED\n            task.error = "permission denied"\n            repo.update_task(task)\n            raise CapabilityError("agent lacks execution permission")''',
     '''        pass''',
     ["tests/test_integration_security.py::test_permission_denied_audited"]),
    ("MCP token check", "src/agent_orchestrator/security/mcp_auth.py",
     '''        if not token:\n            raise MCPAuthError("missing token")''',
     '''        if False:\n            raise MCPAuthError("missing token")''',
     ["tests/test_integration_security.py::test_mcp_auth"]),
    ("UI auth token check", "src/agent_orchestrator/ui/auth.py",
     '''    return hmac.compare_digest(provided, expected)''',
     '''    return True''',
     ["tests/test_ui.py::test_auth_required"]),
    ("UI auth middleware guard", "src/agent_orchestrator/ui/app.py",
     '''        authenticated = check_token(extract_token(request), ui_token)''',
     '''        authenticated = True''',
     ["tests/test_ui.py::test_auth_required"]),
    ("UI html escape guard", "src/agent_orchestrator/ui/security.py",
     '''    return html.escape(str(value), quote=True)''',
     '''    return str(value)''',
     ["tests/test_ui.py::test_xss_escaping_helper"]),
    ("UI host header validation", "src/agent_orchestrator/ui/app.py",
     '''            if host not in {"127.0.0.1", "localhost", "[::1]", "::1"}:''',
     '''            if False:''',
     ["tests/test_ui.py::test_host_header_validation"]),
    ("UI login token check", "src/agent_orchestrator/ui/app.py",
     '''        if not check_token(token, ui_token):''',
     '''        if False:''',
     ["tests/test_ui.py::test_login_wrong_token"]),
    ("UI login rate limit", "src/agent_orchestrator/ui/app.py",
     '''        if _rate_limited(ip):''',
     '''        if False:''',
     ["tests/test_ui.py::test_login_rate_limit"]),
    ("MCP tool permission check", "src/agent_orchestrator/security/mcp_auth.py",
     '''        if not p.has(Permission.MCP_TOOL):\n            raise MCPAuthError(f"agent {agent_id} not allowed to use MCP tools")''',
     '''        pass''',
     ["tests/test_integration_security.py::test_mcp_auth"]),
    ("self-approval block", "src/agent_orchestrator/review/policy.py",
     '''        if reviewer_id == author_id and self.mode == ReviewMode.INDEPENDENT:\n            return False''',
     '''        return True''',
     ["tests/test_security_reliability.py::test_review_policy_self_approval", "tests/test_integration_security.py::test_independent_review_blocks_self_approval"]),
    ("duplicate execution guard", "src/agent_orchestrator/core/engine.py",
     '''        running_execs = [e for e in repo.list_executions(task_id) if e.status in (ExecutionStatus.QUEUED, ExecutionStatus.RUNNING)]\n        if running_execs:\n            raise DuplicateExecutionError(f"task {task_id} already running")''',
     '''        pass''',
     ["tests/test_integration_security.py::test_duplicate_execution_blocked"]),
]

results = []
for name, fpath, old, new, tests in mutations:
    full = os.path.join(ROOT, fpath)
    src = open(full).read()
    if old not in src:
        results.append((name, "PATCH_NOT_FOUND", "n/a", "no"))
        continue
    open(full, "w").write(src.replace(old, new, 1))
    rc, summary = run_tests(tests)
    # restore
    subprocess.run(["git", "checkout", "--", fpath], cwd=ROOT)
    restored = (open(full).read() == src)
    results.append((name, "FAIL" if rc != 0 else "PASS", summary, "yes" if restored else "NO"))

print("\nMutation table:")
print(f"{'Guard':<32} {'Tests':<8} {'Summary':<60} {'Restored'}")
for r in results:
    print(f"{r[0]:<32} {r[1]:<8} {r[2]:<60} {r[3]}")
