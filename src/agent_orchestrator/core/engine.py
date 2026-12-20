"""Core orchestration engine."""
from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set

from ..adapters.base import AgentAdapter
from ..config.settings import OrchestratorConfig
from ..core.enums import (
    AgentStatus,
    CheckpointType,
    ExecutionStatus,
    Priority,
    ReviewVerdict,
    TaskStatus,
)
from ..core.exceptions import (
    AgentNotFoundError,
    CapabilityError,
    DuplicateExecutionError,
    NotFoundError,
    TaskNotFoundError,
)
from ..core.models import (
    AgentInfo,
    Checkpoint,
    Decision,
    ExecutionRecord,
    GitCommitRecord,
    Message,
    Project,
    Review,
    Task,
    TaskSpec,
    TestResult,
)
from ..deps.manager import DependencyManager
from ..security.permissions import Permission, PermissionRegistry
from ..reliability.heartbeat import HeartbeatTracker
from ..reliability.cancellation import CancellationRegistry
from ..reliability.retry import RetryPolicy
from ..review.policy import ReviewPolicy, ReviewMode
from ..memory.database import migrate
from ..git.integration import GitManager
from ..memory.database import make_session_factory
from ..memory.repository import Repository
from ..registry.registry import AgentRegistry
from ..logging.setup import get_logger

logger = get_logger("orchestrator")


def _new_id(prefix: str) -> str:
    return f"{prefix}{uuid.uuid4().hex[:12]}"


class Orchestrator:
    def __init__(self, config: Optional[OrchestratorConfig] = None, database_url: Optional[str] = None):
        self.config = config or OrchestratorConfig()
        db_url = database_url or self.config.database_url
        from ..memory.database import make_engine

        self.engine = make_engine(db_url)
        # create tables
        from ..memory.database import Base

        Base.metadata.create_all(self.engine)
        migrate(self.engine)
        self.session_factory = make_session_factory(self.engine)
        self.registry = AgentRegistry(self._repo())
        self.git = GitManager(self.config)
        self.permissions = PermissionRegistry()
        self.heartbeats = HeartbeatTracker(stale_after=self.config.stale_worker_seconds)
        self.cancellations = CancellationRegistry()
        self._running: Dict[str, asyncio.Task] = {}
        self._lock = asyncio.Lock()

    def _repo(self) -> Repository:
        return Repository(self.session_factory())

    # ---------- Projects ----------
    def create_project(self, name: str, objective: str, description: str = "", config: Optional[Dict[str, Any]] = None) -> Project:
        repo = self._repo()
        pid = _new_id("proj_")
        project = Project(id=pid, name=name, objective=objective, description=description, config=config or {})
        repo.create_project(project)
        repo.audit("project.created", project_id=pid, details={"name": name})
        return project

    def get_project(self, project_id: str) -> Project:
        p = self._repo().get_project(project_id)
        if p is None:
            raise NotFoundError(f"project {project_id} not found")
        return p

    def list_projects(self) -> List[Project]:
        return self._repo().list_projects()

    # ---------- Tasks ----------
    def create_task(self, project_id: str, spec: TaskSpec) -> Task:
        repo = self._repo()
        if repo.get_project(project_id) is None:
            raise NotFoundError(f"project {project_id} not found")
        tid = spec.id or _new_id("task_")
        task = Task(
            id=tid,
            project_id=project_id,
            title=spec.title,
            description=spec.description,
            required_capabilities=set(spec.required_capabilities),
            priority=spec.priority,
            dependencies=list(spec.dependencies),
            acceptance_criteria=list(spec.acceptance_criteria),
            timeout_seconds=spec.timeout_seconds or self.config.default_task_timeout,
            max_attempts=spec.max_attempts if hasattr(spec, "max_attempts") else self.config.default_max_attempts,
            review_required=spec.review_required,
            metadata=dict(spec.metadata),
        )
        if task.max_attempts is None:
            task.max_attempts = self.config.default_max_attempts
        repo.create_task(task)
        repo.audit("task.created", project_id=project_id, details={"task_id": tid})
        return task

    def get_task(self, task_id: str) -> Task:
        t = self._repo().get_task(task_id)
        if t is None:
            raise TaskNotFoundError(f"task {task_id} not found")
        return t

    def list_tasks(self, project_id: Optional[str] = None) -> List[Task]:
        return self._repo().list_tasks(project_id)

    def update_task_status(self, task_id: str, status: TaskStatus, **kwargs) -> Task:
        repo = self._repo()
        task = repo.get_task(task_id)
        if task is None:
            raise TaskNotFoundError(task_id)
        task.status = status
        for k, v in kwargs.items():
            if hasattr(task, k):
                setattr(task, k, v)
        task.updated_at = datetime.now(timezone.utc)
        repo.update_task(task)
        return task

    # ---------- Agents ----------
    def register_agent(self, adapter: AgentAdapter, priority: int = 50, max_concurrent: int = 1, permissions=None, allowed_paths=None, allowed_commands=None) -> AgentInfo:
        info = self.registry.register(adapter, priority=priority, max_concurrent=max_concurrent)
        # default permissions: permissive for backward compat but explicit
        if permissions is None:
            from ..security.permissions import Permission

            permissions = {Permission.READ_ONLY}
        perms_set = set(permissions)
        info.permissions = {p.value if hasattr(p, "value") else str(p) for p in perms_set}
        info.allowed_paths = set(allowed_paths or [])
        info.allowed_commands = set(allowed_commands or [])
        # apply config overrides
        cfg = self.config.agents.get(adapter.agent_id)
        if cfg is not None:
            if cfg.priority is not None:
                info.priority = cfg.priority
            if cfg.model:
                info.model = cfg.model
            if cfg.cost_limit is not None:
                info.cost_limit = cfg.cost_limit
            if cfg.max_concurrent:
                info.max_concurrent = cfg.max_concurrent
        self._repo().upsert_agent(info)
        # central permission registry
        from ..security.permissions import Permission

        perm_objs = set()
        for p in info.permissions:
            try:
                perm_objs.add(Permission(p))
            except Exception:
                pass
        self.permissions.grant(adapter.agent_id, perm_objs, allowed_paths=info.allowed_paths, allowed_commands=info.allowed_commands)
        # propagate permissions to adapter (for sandbox mount decisions etc.)
        if hasattr(adapter, "permissions"):
            adapter.permissions = set(info.permissions)
        if hasattr(adapter, "granted_permissions"):
            adapter.granted_permissions = set(info.permissions)
        self._repo().audit("agent.registered", details={"agent_id": adapter.agent_id, "permissions": sorted(info.permissions)})
        return info

    def list_agents(self) -> List[AgentInfo]:
        return self.registry.list_agents()

    async def agent_health(self, agent_id: str) -> bool:
        return await self.registry.health_check(agent_id)

    # ---------- Assignment ----------
    def _eligible_agents(self, task: Task) -> List[AgentInfo]:
        caps = set(task.required_capabilities)
        candidates = self.registry.find_capable(caps)
        # filter enabled via config? config agents with enabled False
        out = []
        for a in candidates:
            cfg = self.config.agents.get(a.id)
            if cfg is not None and not cfg.enabled:
                continue
            if a.status.value == "offline":
                continue
            out.append(a)
        return out

    def assign_task(self, task_id: str, agent_id: Optional[str] = None) -> Task:
        repo = self._repo()
        task = repo.get_task(task_id)
        if task is None:
            raise TaskNotFoundError(task_id)
        if agent_id is None:
            candidates = self._eligible_agents(task)
            if not candidates:
                raise AgentNotFoundError("no capable agent available")
            agent_id = candidates[0].id
        agent = repo.get_agent(agent_id)
        if agent is None:
            raise AgentNotFoundError(agent_id)
        # capability check
        if not set(task.required_capabilities).issubset(agent.capabilities):
            raise CapabilityError("agent lacks capabilities")
        # permission check
        perms = self.permissions.get(agent_id)
        from ..security.permissions import Permission

        if not (perms.has(Permission.FILE_READ) or perms.has(Permission.TERMINAL_EXECUTE) or perms.has(Permission.MCP_TOOL) or perms.has(Permission.FILE_WRITE) or perms.has(Permission.NETWORK)):
            self._repo().audit("permission.denied", project_id=task.project_id, details={"task_id": task_id, "agent_id": agent_id, "reason": "no execution permission"})
            raise CapabilityError("agent lacks execution permission")
        task.assigned_agent_id = agent_id
        task.status = TaskStatus.ASSIGNED
        task.updated_at = datetime.now(timezone.utc)
        repo.update_task(task)
        repo.create_assignment(task_id, agent_id)
        repo.audit("task.assigned", project_id=task.project_id, details={"task_id": task_id, "agent_id": agent_id})
        return task

    def auto_assign_project(self, project_id: str) -> List[Task]:
        tasks = self._repo().list_tasks(project_id)
        task_map = {t.id: t for t in tasks}
        dm = DependencyManager(task_map)
        order = dm.topological_order()
        assigned = []
        for tid in order:
            task = task_map[tid]
            if task.status not in (TaskStatus.PENDING,):
                continue
            # only assign if dependencies done or none; scheduler will handle run order, but assignment can happen now
            try:
                self.assign_task(task.id)
                assigned.append(self.get_task(task.id))
            except Exception as e:
                logger.warning("could not assign %s: %s", task.id, e)
        return assigned

    # ---------- Execution ----------
    async def run_task(self, task_id: str) -> ExecutionRecord:
        repo = self._repo()
        task = repo.get_task(task_id)
        if task is None:
            raise TaskNotFoundError(task_id)
        # recover stale workers before execution
        self.recover_stale_workers(task.project_id)
        task = repo.get_task(task_id)
        if task.assigned_agent_id is None:
            self.assign_task(task_id)
            task = repo.get_task(task_id)
        agent_id = task.assigned_agent_id
        # if assigned agent is stale, attempt reassignment
        if self.heartbeats.is_stale(agent_id):
            self.recover_stale_workers(task.project_id)
            task = repo.get_task(task_id)
            if task.assigned_agent_id is not None and task.assigned_agent_id != agent_id:
                agent_id = task.assigned_agent_id
        adapter = self.registry.get_adapter(agent_id)
        if adapter is None:
            raise AgentNotFoundError(agent_id)

        # atomic claim across workers/processes
        if not repo.claim_task(task_id):
            raise DuplicateExecutionError(f"task {task_id} already running")
        # duplicate execution protection (in-process fallback)
        running_execs = [e for e in repo.list_executions(task_id) if e.status in (ExecutionStatus.QUEUED, ExecutionStatus.RUNNING)]
        if len(running_execs) > 1:
            raise DuplicateExecutionError(f"task {task_id} already running")

        # cancellation check
        if self.cancellations.is_cancelled(task_id):
            task.status = TaskStatus.CANCELLED
            task.updated_at = datetime.now(timezone.utc)
            repo.update_task(task)
            raise ExecutionError("task cancelled")

        # permission recheck
        perms = self.permissions.get(agent_id)
        from ..security.permissions import Permission

        # adapter-specific required permissions
        reqs = getattr(adapter, "required_permissions", None)
        if not reqs:
            reqs = {Permission.FILE_WRITE}
        missing = [p for p in reqs if not perms.has(p)]
        if missing:
            req = missing[0]
            repo.audit("permission.denied", project_id=task.project_id, details={"task_id": task_id, "agent_id": agent_id, "reason": f"missing {req.value}"})
            task.status = TaskStatus.FAILED
            task.error = "permission denied"
            repo.update_task(task)
            raise CapabilityError("agent lacks execution permission")

        # heartbeat
        self.heartbeats.beat(agent_id)

        max_attempts = task.max_attempts or self.config.default_max_attempts
        policy = RetryPolicy(max_attempts=max_attempts, base_delay=1.0, multiplier=self.config.retry_backoff_base, max_delay=60.0)

        final_ex = None
        while task.attempts < max_attempts:
            # cancellation check each attempt
            if self.cancellations.is_cancelled(task_id):
                task.status = TaskStatus.CANCELLED
                task.updated_at = datetime.now(timezone.utc)
                repo.update_task(task)
                raise ExecutionError("task cancelled")

            task.attempts += 1
            task.status = TaskStatus.RUNNING
            task.started_at = task.started_at or datetime.now(timezone.utc)
            task.updated_at = datetime.now(timezone.utc)
            repo.update_task(task)

            ex = ExecutionRecord(
                id=_new_id("exec_"),
                task_id=task_id,
                agent_id=agent_id,
                status=ExecutionStatus.RUNNING,
                started_at=datetime.now(timezone.utc),
                attempt=task.attempts,
            )
            repo.create_execution(ex)

            self.create_checkpoint(task.project_id, task_id, CheckpointType.AUTO, {"status": "started", "attempt": task.attempts})
            self.heartbeats.beat(agent_id)

            timeout = task.timeout_seconds or self.config.default_task_timeout
            try:
                result_ex = await asyncio.wait_for(adapter.execute(task, {}), timeout=timeout)
                ex.status = result_ex.status
                ex.output = result_ex.output
                ex.error = result_ex.error
                ex.usage = result_ex.usage
                ex.cost = result_ex.cost
            except asyncio.TimeoutError:
                ex.status = ExecutionStatus.TIMED_OUT
                ex.error = "execution timed out"
            except Exception as e:  # noqa
                ex.status = ExecutionStatus.FAILED
                ex.error = str(e)

            ex.completed_at = datetime.now(timezone.utc)
            repo.update_execution(ex)
            final_ex = ex

            # update task (ignore late results from a reassigned worker)
            task = repo.get_task(task_id)
            if task.assigned_agent_id is not None and task.assigned_agent_id != agent_id:
                repo.audit("task.late_result_ignored", project_id=task.project_id, details={"task_id": task_id, "agent_id": agent_id})
                break
            if ex.status == ExecutionStatus.SUCCEEDED:
                task.status = TaskStatus.IN_REVIEW if task.review_required else TaskStatus.COMPLETED
                task.result = ex.output
                if not task.review_required:
                    task.completed_at = datetime.now(timezone.utc)
                task.updated_at = datetime.now(timezone.utc)
                repo.update_task(task)
                break
            else:
                task.status = TaskStatus.FAILED
                task.error = ex.error
                task.updated_at = datetime.now(timezone.utc)
                repo.update_task(task)
                # backoff before retry
                if task.attempts < max_attempts:
                    await asyncio.sleep(policy.delay_for(task.attempts))

        if final_ex is None:
            raise ExecutionError("no execution attempted")

        # agent status back to available (simple)
        agent_info = repo.get_agent(agent_id)
        if agent_info is not None:
            agent_info.status = AgentStatus.AVAILABLE
            repo.upsert_agent(agent_info)

        repo.audit("task.executed", project_id=task.project_id, details={"task_id": task_id, "status": final_ex.status.value, "attempts": task.attempts})
        return final_ex

    async def run_ready_tasks(self, project_id: str, max_concurrent: Optional[int] = None) -> List[ExecutionRecord]:
        mc = max_concurrent or self.config.max_concurrent_tasks
        self.recover_stale_workers(project_id)
        repo = self._repo()
        tasks = repo.list_tasks(project_id)
        task_map = {t.id: t for t in tasks}
        dm = DependencyManager(task_map)
        # candidates: pending/assigned tasks whose deps done
        ready = []
        for t in tasks:
            if t.status in (TaskStatus.PENDING, TaskStatus.ASSIGNED, TaskStatus.FAILED) and (t.status != TaskStatus.FAILED or t.attempts < t.max_attempts):
                if t.status == TaskStatus.FAILED and t.attempts >= t.max_attempts:
                    continue
                if dm.can_run(t):
                    ready.append(t)
        # assign if needed
        for t in ready:
            if t.assigned_agent_id is None:
                try:
                    self.assign_task(t.id)
                except Exception as e:
                    logger.warning("assign failed %s: %s", t.id, e)
        # refresh
        tasks = repo.list_tasks(project_id)
        task_map = {t.id: t for t in tasks}
        ready_ids = []
        for t in tasks:
            if t.status in (TaskStatus.ASSIGNED,) and DependencyManager(task_map).can_run(t):
                ready_ids.append(t.id)
            elif t.status == TaskStatus.PENDING and DependencyManager(task_map).can_run(t):
                # try assign
                try:
                    self.assign_task(t.id)
                    ready_ids.append(t.id)
                except Exception:
                    pass
        # limit concurrency
        sem = asyncio.Semaphore(mc)

        async def _run(tid):
            async with sem:
                return await self.run_task(tid)

        results = await asyncio.gather(*[_run(tid) for tid in ready_ids], return_exceptions=True)
        out = []
        for r in results:
            if isinstance(r, Exception):
                logger.error("run error: %s", r)
            else:
                out.append(r)
        return out

    # ---------- Messages ----------
    def send_message(self, project_id: str, sender_id: str, content: Dict[str, Any], recipient_id: Optional[str] = None, task_id: Optional[str] = None, mtype: str = "notification") -> Message:
        from ..core.enums import MessageType

        m = Message(
            id=_new_id("msg_"),
            project_id=project_id,
            sender_id=sender_id,
            recipient_id=recipient_id,
            task_id=task_id,
            type=MessageType(mtype),
            content=content,
        )
        self._repo().create_message(m)
        return m

    def list_messages(self, project_id: Optional[str] = None, recipient_id: Optional[str] = None) -> List[Message]:
        return self._repo().list_messages(project_id, recipient_id)

    # ---------- Reviews ----------
    def request_review(self, task_id: str, reviewer_agent_id: str) -> str:
        msg = self.send_message(
            self.get_task(task_id).project_id,
            "orchestrator",
            {"task_id": task_id, "action": "review_requested"},
            recipient_id=reviewer_agent_id,
            task_id=task_id,
            mtype="review_request",
        )
        return msg.id

    def submit_review(self, task_id: str, reviewer_agent_id: str, verdict: str, comments: str = "", issues: Optional[List[str]] = None) -> Review:
        from ..core.enums import ReviewVerdict

        r = Review(
            id=_new_id("rev_"),
            task_id=task_id,
            reviewer_agent_id=reviewer_agent_id,
            verdict=ReviewVerdict(verdict),
            comments=comments,
            issues=issues or [],
        )
        self._repo().create_review(r)
        task = self.get_task(task_id)
        # review policy
        mode = task.metadata.get("review_mode", "optional")
        try:
            policy = ReviewPolicy(mode=ReviewMode(mode))
        except Exception:
            policy = ReviewPolicy(mode=ReviewMode.OPTIONAL)
        author_id = task.assigned_agent_id or ""
        if verdict == "approved":
            if not policy.can_approve(reviewer_agent_id, author_id):
                # reject self-approval
                task.status = TaskStatus.REJECTED
                task.updated_at = datetime.now(timezone.utc)
                self._repo().update_task(task)
                self._repo().audit("review.self_approval_blocked", project_id=task.project_id, details={"task_id": task_id, "reviewer": reviewer_agent_id})
                return r
            task.status = TaskStatus.COMPLETED
            task.completed_at = datetime.now(timezone.utc)
        elif verdict in ("rejected", "needs_changes"):
            task.status = TaskStatus.REJECTED
        # if mandatory/independent review required and not approved, keep in_review? already rejected
        task.updated_at = datetime.now(timezone.utc)
        self._repo().update_task(task)
        self._repo().audit("task.reviewed", project_id=task.project_id, details={"task_id": task_id, "verdict": verdict})
        return r

    def list_reviews(self, task_id: Optional[str] = None) -> List[Review]:
        return self._repo().list_reviews(task_id)

    # ---------- Test results ----------
    def record_test_result(self, project_id: str, name: str, passed: bool, output: str = "", task_id: Optional[str] = None, duration: Optional[float] = None) -> TestResult:
        t = TestResult(id=_new_id("tr_"), project_id=project_id, task_id=task_id, name=name, passed=passed, output=output, duration_seconds=duration)
        self._repo().create_test_result(t)
        return t

    # ---------- Checkpoints ----------
    def create_checkpoint(self, project_id: str, task_id: Optional[str], ctype: CheckpointType, state: Dict[str, Any]) -> Checkpoint:
        c = Checkpoint(id=_new_id("cp_"), project_id=project_id, task_id=task_id, type=ctype, state=state)
        self._repo().create_checkpoint(c)
        return c

    def list_checkpoints(self, project_id: Optional[str] = None) -> List[Checkpoint]:
        return self._repo().list_checkpoints(project_id)

    # ---------- Decisions ----------
    def record_decision(self, project_id: str, title: str, description: str = "", made_by: str = "orchestrator") -> Decision:
        d = Decision(id=_new_id("dec_"), project_id=project_id, title=title, description=description, made_by=made_by)
        self._repo().create_decision(d)
        return d

    # ---------- Git ----------
    def git_commit(self, project_id: str, repo_path: str, message: str, task_id: Optional[str] = None, author: str = "orchestrator") -> Optional[GitCommitRecord]:
        h = self.git.commit(repo_path, message, author)
        if h is None:
            return None
        g = GitCommitRecord(id=_new_id("git_"), project_id=project_id, task_id=task_id, commit_hash=h, message=message, author=author)
        self._repo().create_git_commit(g)
        return g

    # ---------- Verification ----------
    def verify_project(self, project_id: str) -> Dict[str, Any]:
        repo = self._repo()
        tasks = repo.list_tasks(project_id)
        tests = repo.list_test_results(project_id)
        issues = []
        incomplete = [t for t in tasks if t.status not in (TaskStatus.COMPLETED,)]
        if incomplete:
            issues.append(f"{len(incomplete)} tasks not completed")
        failed_tests = [t for t in tests if not t.passed]
        if failed_tests:
            issues.append(f"{len(failed_tests)} tests failed")
        status = "complete" if not issues else "incomplete"
        self._repo().audit("project.verified", project_id=project_id, details={"status": status, "issues": issues})
        return {"project_id": project_id, "status": status, "issues": issues, "total_tasks": len(tasks), "completed_tasks": len(tasks) - len(incomplete), "tests": len(tests), "failed_tests": len(failed_tests)}

    # ---------- Recovery ----------
    def recover_interrupted(self) -> List[str]:
        repo = self._repo()
        recovered = []
        # find tasks stuck in running/assigned
        for project in repo.list_projects():
            tasks = repo.list_tasks(project.id)
            for t in tasks:
                if t.status in (TaskStatus.RUNNING, TaskStatus.ASSIGNED):
                    # reset to pending if not completed
                    t.status = TaskStatus.PENDING
                    t.updated_at = datetime.now(timezone.utc)
                    repo.update_task(t)
                    recovered.append(t.id)
                    repo.audit("task.recovered", project_id=project.id, details={"task_id": t.id})
        return recovered

    def stale_workers(self, seconds: Optional[int] = None) -> List[str]:
        # detect agents busy too long not implemented deeply; return []
        return []

    def recover_stale_workers(self, project_id=None, now=None) -> List[str]:
        """Detect stale workers and reassign their tasks to other eligible agents."""
        if isinstance(project_id, (int, float)):
            now = project_id
            project_id = None
        if now is None:
            now = __import__("time").time()
        stale = set(self.heartbeats.stale_workers(now))
        if not stale:
            return []

        repo = self._repo()
        projects = [repo.get_project(project_id)] if project_id else repo.list_projects()
        projects = [p for p in projects if p is not None]
        reassigned: List[str] = []
        for project in projects:
            for task in repo.list_tasks(project.id):
                worker_id = task.assigned_agent_id
                if worker_id is None:
                    worker_id = repo.get_task_assignee(task.id)
                if worker_id not in stale:
                    continue
                if task.status not in (TaskStatus.RUNNING, TaskStatus.ASSIGNED):
                    continue
                if task.status == TaskStatus.COMPLETED:
                    continue
                old_worker = worker_id
                if task.assigned_agent_id is None:
                    task.assigned_agent_id = worker_id
                # audit stale detection
                repo.audit(
                    "worker.stale",
                    project_id=project.id,
                    details={"task_id": task.id, "worker": old_worker},
                )
                # cancel and mark any running/queued executions so no duplicate execution
                for ex in repo.list_executions(task.id):
                    if ex.status in (ExecutionStatus.RUNNING, ExecutionStatus.QUEUED):
                        adapter = self.registry.get_adapter(ex.agent_id)
                        if adapter is not None:
                            try:
                                res = adapter.cancel(ex.id)
                                if __import__("asyncio").iscoroutine(res):
                                    __import__("asyncio").run(res)
                            except Exception:
                                pass
                        ex.status = ExecutionStatus.CANCELLED
                        ex.error = "worker stale"
                        ex.completed_at = datetime.now(timezone.utc)
                        repo.update_execution(ex)

                # respect retry limits
                if task.attempts >= (task.max_attempts or self.config.default_max_attempts):
                    task.status = TaskStatus.FAILED
                    task.error = "worker stale: retry limit reached"
                    task.updated_at = datetime.now(timezone.utc)
                    repo.update_task(task)
                    repo.audit(
                        "task.failed",
                        project_id=project.id,
                        details={"task_id": task.id, "reason": "worker stale, no retries"},
                    )
                    continue

                # recover task to pending
                task.status = TaskStatus.PENDING
                task.assigned_agent_id = None
                task.updated_at = datetime.now(timezone.utc)
                repo.update_task(task)
                repo.audit(
                    "task.recovered",
                    project_id=project.id,
                    details={"task_id": task.id, "worker": old_worker},
                )

                # find another eligible agent, excluding stale workers
                candidates = [
                    a
                    for a in self._eligible_agents(task)
                    if a.id not in stale and a.id != old_worker
                ]
                if not candidates:
                    repo.audit(
                        "reassignment.failed",
                        project_id=project.id,
                        details={"task_id": task.id, "reason": "no eligible agent"},
                    )
                    continue
                new_agent = candidates[0].id
                try:
                    self.assign_task(task.id, new_agent)
                except Exception as e:
                    repo.audit(
                        "reassignment.failed",
                        project_id=project.id,
                        details={"task_id": task.id, "reason": str(e)},
                    )
                    continue
                repo.audit(
                    "task.reassigned",
                    project_id=project.id,
                    details={"task_id": task.id, "from": old_worker, "to": new_agent},
                )
                reassigned.append(task.id)
        return reassigned

    # aliases for compatibility
    def reassign_stale_tasks(self, project_id=None, now=None):
        return self.recover_stale_workers(project_id, now)

    def reassign_stale_task(self, project_id=None, now=None):
        return self.recover_stale_workers(project_id, now)

    def handle_stale_workers(self, project_id=None, now=None):
        return self.recover_stale_workers(project_id, now)

    def handle_stale_worker(self, project_id=None, now=None):
        return self.recover_stale_workers(project_id, now)

    def auto_reassign_stale(self, project_id=None, now=None):
        return self.recover_stale_workers(project_id, now)

    def recover_stale(self, project_id=None, now=None):
        return self.recover_stale_workers(project_id, now)

    # ---------- History ----------
    def project_history(self, project_id: str) -> Dict[str, Any]:
        repo = self._repo()
        return {
            "project": repo.get_project(project_id).model_dump() if repo.get_project(project_id) else None,
            "tasks": [t.model_dump() for t in repo.list_tasks(project_id)],
            "messages": [m.model_dump() for m in repo.list_messages(project_id)],
            "reviews": [r.model_dump() for r in repo.list_reviews()],
            "tests": [t.model_dump() for t in repo.list_test_results(project_id)],
            "checkpoints": [c.model_dump() for c in repo.list_checkpoints(project_id)],
            "decisions": [d.model_dump() for d in repo.list_decisions(project_id)],
            "git_commits": [g.model_dump() for g in repo.list_git_commits(project_id)],
            "audit": repo.list_audit(project_id),
        }
