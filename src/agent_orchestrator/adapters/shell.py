"""Shell agent adapter: runs a subprocess command without shell injection."""
from __future__ import annotations

import asyncio
import datetime
import os
from typing import Any, Dict, Optional, Set

from ..core.enums import ExecutionStatus
from ..core.models import Task
from ..security.shell import safe_run, parse_command_string, ShellSecurityError
from ..security.permissions import Permission
from ..security.sandbox import DEFAULT_IMAGE as _DEFAULT_SANDBOX_IMAGE
from .base import AgentAdapter


class ShellAgentAdapter(AgentAdapter):
    required_permissions = {Permission.TERMINAL_EXECUTE}
    def __init__(
        self,
        agent_id: str,
        name: str = "Shell Agent",
        command_template: str = "echo {title}",
        capabilities: Optional[Set[str]] = None,
        timeout: int = 60,
        working_dir: Optional[str] = None,
        allowed_executables: Optional[Set[str]] = None,
        env_allowlist: Optional[Set[str]] = None,
        sandboxed: bool = False,
        sandbox_image: Optional[str] = None,
        permissions: Optional[Set[str]] = None,
        sandbox_project_writable: Optional[bool] = None,
    ):
        super().__init__(agent_id, name, provider="shell", model="shell-1")
        self._caps = capabilities or {"code_generation", "testing", "git"}
        self.command_template = command_template
        self.timeout = timeout
        self.working_dir = working_dir
        self.allowed_executables = allowed_executables if allowed_executables is not None else {"python", "python3", "echo", "git", "ls", "cat", "pwd"}
        self.env_allowlist = env_allowlist
        self.sandboxed = sandboxed
        self.sandbox_image = sandbox_image
        self.permissions = set(permissions or [])
        self.sandbox_project_writable = sandbox_project_writable
        self._executions: Dict[str, Dict[str, Any]] = {}

    @property
    def capabilities(self) -> Set[str]:
        return set(self._caps)

    async def health_check(self) -> bool:
        return True

    async def execute(self, task, context=None):
        ex = self._make_execution(task, self.agent_id)
        ex.status = ExecutionStatus.RUNNING
        ex.started_at = datetime.datetime.now(datetime.timezone.utc)
        cmd_str = self.command_template.format(title=task.title, description=task.description, task_id=task.id)
        try:
            argv = parse_command_string(cmd_str)
            cwd = self.working_dir or os.getcwd()
            if self.sandboxed:
                from ..security.sandbox import run_sandboxed
                from ..security.permissions import Permission

                # Determine if project mount should be read-only.
                if self.sandbox_project_writable is None:
                    has_write = False
                    for p in self.permissions:
                        val = p.value if hasattr(p, "value") else str(p)
                        if val == Permission.FILE_WRITE.value:
                            has_write = True
                            break
                    project_writable = has_write
                else:
                    project_writable = bool(self.sandbox_project_writable)
                read_only_project = not project_writable

                res = await asyncio.to_thread(
                    run_sandboxed,
                    argv,
                    project_dir=cwd,
                    image=self.sandbox_image or _DEFAULT_SANDBOX_IMAGE,
                    network=False,
                    env_allowlist=self.env_allowlist,
                    timeout=self.timeout,
                    read_only_project=read_only_project,
                    allowed_executables=self.allowed_executables,
                )
            else:
                res = await asyncio.to_thread(
                    safe_run,
                    argv,
                    cwd=cwd,
                    allowed_executables=self.allowed_executables,
                    timeout=self.timeout,
                    env_allowlist=self.env_allowlist,
                )
            if res["returncode"] == 0:
                ex.status = ExecutionStatus.SUCCEEDED
                ex.output = res
            else:
                ex.status = ExecutionStatus.FAILED
                ex.error = res["stderr"] or f"exit {res['returncode']}"
                ex.output = res
        except ShellSecurityError as e:
            ex.status = ExecutionStatus.FAILED
            ex.error = f"security: {e}"
        except Exception as e:  # noqa
            ex.status = ExecutionStatus.FAILED
            ex.error = str(e)
        ex.completed_at = datetime.datetime.now(datetime.timezone.utc)
        self._executions[ex.id] = {"status": ex.status, "output": ex.output, "error": ex.error}
        return ex

    async def get_status(self, execution_id):
        info = self._executions.get(execution_id, {})
        return info.get("status", ExecutionStatus.QUEUED)

    async def get_output(self, execution_id):
        info = self._executions.get(execution_id, {})
        return info.get("output")

    async def cancel(self, execution_id):
        return False
