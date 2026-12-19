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
- Arguments cannot contain shell metacharacters (`; & | \` $ > <`).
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

## Stale Worker Recovery

When a worker stops sending heartbeats it is marked stale. The orchestrator
then cancels the worker's running executions and reassigns the task to another
eligible agent.

Cancel on a stale worker is best-effort. The adapter `cancel` call is made
synchronously and errors are ignored. For an in-process adapter this usually
stops the work. For a real subprocess (for example a shell command or a
container), the process may keep running after cancellation, because the
cancel signal may not reach or stop it. Verify with `docker ps` or the
process list that no orphaned process remains. A late result from the stale
worker is ignored once the task's assigned agent has changed.

## OS-Level Sandbox (Docker)

`security.sandbox.run_sandboxed` runs commands in a short-lived container.

Pinned image: `python:3.11-slim@sha256:d53230baf257e695b3d3096b8bfe47bb24ebde171eb74b9d3c5164cf017849cf`
(override with `ORCH_SANDBOX_IMAGE`).

Exact docker argument list built:
`docker run --rm --name <name> --cap-drop ALL --security-opt no-new-privileges --pids-limit <n> --cpus <n> --network none|bridge --user 1000:1000 --memory <limit> --memory-swap <limit> [--read-only --tmpfs /tmp:rw,noexec,nosuid,size=64m] -v <project>:/workspace[:ro] -w /workspace [-e ...] <image> <argv...>`

Hardening:
- All capabilities dropped (`--cap-drop ALL`).
- No new privileges (`--security-opt no-new-privileges`).
- PID limit (`--pids-limit`).
- CPU limit (`--cpus`).
- Memory limit (`--memory`, `--memory-swap`).
- No host environment passed except allowlisted variables.
- Project directory mounted only; no Docker socket mounted.
- Network disabled by default (`--network none`).
- Root filesystem read-only by default (`--read-only`).

Project mount:
- Read-only unless the agent has `FILE_WRITE` permission.
- Read-write only when `FILE_WRITE` is granted.

Limits of the sandbox:
- Depends on Docker being installed and running; if Docker is missing, execution fails closed.
- Container image supplies its own filesystem; host files outside the project mount are not visible.
- This is OS-level isolation but not a full security boundary against a malicious host kernel or Docker daemon.
- Timeouts kill the container; verify with `docker ps` that none remain.

## HTTP Adapter

`adapters.http.HttpAgentAdapter` calls a remote HTTP endpoint. It runs in-process,
not in the Docker sandbox. It does not provide OS-level isolation.

- API keys come from environment variables only (`auth_env_var`). Keys are never
  stored in the database, logs, audit rows, errors, or task output. A redactor
  scrubs the secret from all strings.
- Requires the `NETWORK` permission and an explicit host allowlist.
- HTTPS only unless `allow_private_targets` (test-only) is set.
- Private and link-local IP targets are blocked by default.
- Redirects are not followed.
- Response bodies are capped at 1 MB.
- Retries: only on connection errors and HTTP 502/503/504; never on timeout.
  Default `max_retries=0` to avoid stacking with engine retries. Engine retries
  are the outer layer; the adapter does not retry on timeout.
- Cancellation: limited under stdlib urllib; an in-flight request runs to its
  timeout. Documented limit.
- Audit rows do not include query strings, request bodies, or response text.
