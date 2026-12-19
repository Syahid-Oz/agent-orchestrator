"""Secure shell/command execution without shell injection."""
from __future__ import annotations

import os
import shlex
import subprocess
from pathlib import Path
from typing import List, Optional, Sequence

from .file_guard import FileAccessError


class ShellSecurityError(Exception):
    pass


def validate_command(argv: Sequence[str], allowed_executables: Optional[set] = None) -> List[str]:
    if not argv:
        raise ShellSecurityError("empty command")
    # argv must be list of strings, no shell metacharacters
    for part in argv:
        if not isinstance(part, str):
            raise ShellSecurityError("command parts must be strings")
        if "\x00" in part:
            raise ShellSecurityError("null byte in argument")
    exe = argv[0]
    if allowed_executables is not None and exe not in allowed_executables:
        raise ShellSecurityError(f"executable not allowed: {exe}")
    # block obvious shell metacharacters in any part
    forbidden = [";", "&", "|", "`", "$", ">", "<", "\n", "\r"]
    for part in argv:
        for ch in forbidden:
            if ch in part:
                raise ShellSecurityError(f"forbidden character {ch!r} in argument")
    return list(argv)


def safe_run(
    argv: Sequence[str],
    cwd: str,
    allowed_executables: Optional[set] = None,
    timeout: int = 30,
    env_allowlist: Optional[set] = None,
    max_output: int = 1_000_000,
) -> dict:
    """Run a command without shell. Returns dict with stdout, stderr, returncode."""
    argv = validate_command(argv, allowed_executables)
    # restrict cwd
    cwd_path = Path(cwd).resolve()
    if not cwd_path.exists() or not cwd_path.is_dir():
        raise ShellSecurityError("invalid working directory")
    # environment
    if env_allowlist is None:
        env_allowlist = {"PATH", "LANG", "LC_ALL", "PYTHONPATH", "HOME", "USER", "TMP", "TEMP", "TMPDIR"}
    env = {k: v for k, v in os.environ.items() if k in env_allowlist}
    try:
        proc = subprocess.run(
            argv,
            cwd=str(cwd_path),
            shell=False,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
        )
    except subprocess.TimeoutExpired as e:
        raise TimeoutError(f"command timed out after {timeout}s")
    stdout = proc.stdout or ""
    stderr = proc.stderr or ""
    if len(stdout) > max_output:
        stdout = stdout[:max_output] + "...[truncated]"
    if len(stderr) > max_output:
        stderr = stderr[:max_output] + "...[truncated]"
    return {"stdout": stdout, "stderr": stderr, "returncode": proc.returncode}


def parse_command_string(cmd: str) -> List[str]:
    """Parse a command string safely into argv using shlex (no shell execution)."""
    try:
        return shlex.split(cmd)
    except ValueError as e:
        raise ShellSecurityError(f"invalid command: {e}")
