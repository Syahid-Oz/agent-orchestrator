# Security Model

## Agent Permissions

Every agent has an explicit permission set managed by the Orchestrator.
Default registration grants a broad set for backward compatibility; production
deployments should grant only the minimum required permissions.

Permissions: read_only, file_read, file_write, terminal_execute, git_read,
git_write, mcp_tool, network.

## Shell Execution

ShellAgentAdapter uses `security.shell.safe_run` with these rules:
- No shell is invoked (`shell=False`).
- Commands are parsed with `shlex.split` and validated.
- Executable must be in the allowlist.
- Arguments cannot contain shell metacharacters (`; & | \` $ > < newline`).
- Working directory is restricted.
- Timeouts are enforced.
- Environment variables are filtered by allowlist.

These restrictions reduce command injection risk. They do not provide full
OS-level sandbox isolation.

## File Access

`security.file_guard.safe_resolve` restricts paths to an approved base directory.
It blocks directory traversal, absolute paths outside the base, and sensitive
files (`.env`, SSH keys). Symlinks are resolved and checked against the base.

This is application-level enforcement, not kernel-level isolation.

## MCP Authentication

Local stdio deployments trust the local process and user. No token is required
unless `ORCH_MCP_TOKENS` is set.

For network-accessible deployments, set `ORCH_MCP_TOKENS=token:agent,token2:agent2`.
Tool calls must pass `auth_token`. Unauthorized calls are rejected and audited.

Credentials must never be logged; error messages avoid echoing tokens.

## Audit Logging

Permission denials, MCP tool calls, task assignments, and reviews are recorded
in the audit log.
