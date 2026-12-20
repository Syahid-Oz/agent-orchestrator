"""OS-level sandbox for command execution using Docker containers.

Runs a command inside a short-lived container. Only the project directory is
mounted. Network is disabled by default. Host environment variables are not
passed unless explicitly allowlisted.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import uuid
from pathlib import Path
from typing import Optional, Sequence, Set

from .shell import validate_command


class SandboxError(Exception):
    pass


class SandboxUnavailableError(SandboxError):
    pass


# Pinned image with digest. Override with ORCH_SANDBOX_IMAGE if needed.
DEFAULT_IMAGE = os.environ.get(
    "ORCH_SANDBOX_IMAGE",
    "python:3.11-slim@sha256:d53230baf257e695b3d3096b8bfe47bb24ebde171eb74b9d3c5164cf017849cf",
)


def docker_available() -> bool:
    return shutil.which("docker") is not None


def _docker_path(p: str) -> str:
    return str(Path(p).resolve()).replace("\\", "/")


def run_sandboxed(
    argv: Sequence[str],
    project_dir: str,
    *,
    image: str = DEFAULT_IMAGE,
    network: bool = False,
    env_allowlist: Optional[Set[str]] = None,
    timeout: int = 30,
    memory_limit: str = "256m",
    read_only_root: bool = True,
    read_only_project: bool = False,
    pids_limit: int = 64,
    cpus: str = "0.5",
    allowed_executables: Optional[Set[str]] = None,
) -> dict:
    """Run argv in an isolated Docker container. Returns stdout/stderr/returncode.

    Fails closed: raises SandboxUnavailableError when docker is missing.
    """
    if not docker_available():
        raise SandboxUnavailableError("docker executable not found")
    if env_allowlist is None:
        env_allowlist = set()

    # Validate command (metacharacters, null bytes, allowlist).
    validate_command(list(argv), allowed_executables)

    pd = Path(project_dir)
    if not pd.exists() or not pd.is_dir():
        raise SandboxError(f"project_dir is not a directory: {project_dir}")

    name = "orch-sandbox-" + uuid.uuid4().hex[:12]

    cmd: list[str] = ["docker", "run", "--rm", "--name", name]
    # Hardening
    cmd += ["--cap-drop", "ALL"]
    cmd += ["--security-opt", "no-new-privileges"]
    cmd += ["--pids-limit", str(pids_limit)]
    cmd += ["--cpus", str(cpus)]
    if network:
        cmd += ["--network", "bridge"]
    else:
        cmd += ["--network", "none"]
    cmd += ["--user", "1000:1000"]
    cmd += ["--memory", memory_limit]
    cmd += ["--memory-swap", memory_limit]
    if read_only_root:
        cmd += ["--read-only", "--tmpfs", "/tmp:rw,noexec,nosuid,size=64m"]
    host_path = _docker_path(str(pd))
    mount = f"{host_path}:/workspace"
    if read_only_project:
        mount += ":ro"
    cmd += ["-v", mount]
    cmd += ["-w", "/workspace"]
    for key in sorted(env_allowlist):
        if key in os.environ:
            cmd += ["-e", f"{key}={os.environ[key]}"]
    cmd += [image]
    cmd += [str(x) for x in argv]

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            env={"PATH": os.environ.get("PATH", "")},
        )
    except subprocess.TimeoutExpired:
        try:
            subprocess.run(["docker", "kill", name], capture_output=True, timeout=10)
        except Exception:
            pass
        raise TimeoutError(f"command timed out after {timeout}s")
    finally:
        try:
            subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=10)
        except Exception:
            pass

    stdout = proc.stdout or ""
    stderr = proc.stderr or ""
    max_output = 1_000_000
    if len(stdout) > max_output:
        stdout = stdout[:max_output] + "...[truncated]"
    if len(stderr) > max_output:
        stderr = stderr[:max_output] + "...[truncated]"
    return {"stdout": stdout, "stderr": stderr, "returncode": proc.returncode}