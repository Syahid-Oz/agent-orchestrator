"""Repository abstraction over SQLAlchemy."""
from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import update as sa_update
from sqlalchemy.orm import Session

from ..core.enums import TaskStatus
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
    TestResult,
)
from .database import (
    AgentORM,
    AssignmentORM,
    AuditLogORM,
    CheckpointORM,
    DecisionORM,
    ExecutionORM,
    GitCommitORM,
    MessageORM,
    ProjectORM,
    ReviewORM,
    TaskORM,
    TestResultORM,
)


def _j(v):
    if v is None:
        return None
    return json.dumps(v)


def _uj(v):
    if v is None:
        return None
    try:
        return json.loads(v)
    except Exception:
        return None


def _new_id(prefix: str = "") -> str:
    return f"{prefix}{uuid.uuid4().hex[:12]}"


class Repository:
    def __init__(self, session: Session):
        self.s = session

    # Projects
    def create_project(self, project: Project) -> Project:
        o = ProjectORM(
            id=project.id,
            name=project.name,
            objective=project.objective,
            description=project.description,
            status=project.status,
            config_json=_j(project.config),
            metadata_json=_j(project.metadata),
            created_at=project.created_at,
            updated_at=project.updated_at,
        )
        self.s.add(o)
        self.s.commit()
        return project

    def get_project(self, pid: str) -> Optional[Project]:
        o = self.s.get(ProjectORM, pid)
        if not o:
            return None
        return Project(
            id=o.id,
            name=o.name,
            objective=o.objective,
            description=o.description,
            status=o.status,
            config=_uj(o.config_json) or {},
            metadata=_uj(o.metadata_json) or {},
            created_at=o.created_at,
            updated_at=o.updated_at,
        )

    def list_projects(self) -> List[Project]:
        return [self._project_from(o) for o in self.s.query(ProjectORM).all()]

    def _project_from(self, o):
        return Project(
            id=o.id,
            name=o.name,
            objective=o.objective,
            description=o.description,
            status=o.status,
            config=_uj(o.config_json) or {},
            metadata=_uj(o.metadata_json) or {},
            created_at=o.created_at,
            updated_at=o.updated_at,
        )

    def update_project(self, project: Project) -> None:
        o = self.s.get(ProjectORM, project.id)
        if not o:
            return
        o.name = project.name
        o.objective = project.objective
        o.description = project.description
        o.status = project.status
        o.config_json = _j(project.config)
        o.metadata_json = _j(project.metadata)
        o.updated_at = project.updated_at
        self.s.commit()

    # Tasks
    def create_task(self, task: Task) -> Task:
        o = TaskORM(
            id=task.id,
            project_id=task.project_id,
            title=task.title,
            description=task.description,
            status=task.status.value,
            required_capabilities_json=_j(sorted(task.required_capabilities)),
            priority=task.priority.value,
            dependencies_json=_j(task.dependencies),
            assigned_agent_id=task.assigned_agent_id,
            acceptance_criteria_json=_j(task.acceptance_criteria),
            result_json=_j(task.result),
            error=task.error,
            attempts=task.attempts,
            max_attempts=task.max_attempts,
            timeout_seconds=task.timeout_seconds,
            review_required=task.review_required,
            metadata_json=_j(task.metadata),
            created_at=task.created_at,
            updated_at=task.updated_at,
            started_at=task.started_at,
            completed_at=task.completed_at,
        )
        self.s.add(o)
        self.s.commit()
        return task

    def get_task(self, tid: str) -> Optional[Task]:
        o = self.s.get(TaskORM, tid)
        if not o:
            return None
        return self._task_from(o)

    def _task_from(self, o) -> Task:
        from ..core.enums import Priority, TaskStatus

        return Task(
            id=o.id,
            project_id=o.project_id,
            title=o.title,
            description=o.description,
            status=TaskStatus(o.status),
            required_capabilities=set(_uj(o.required_capabilities_json) or []),
            priority=Priority(o.priority),
            dependencies=_uj(o.dependencies_json) or [],
            assigned_agent_id=o.assigned_agent_id,
            acceptance_criteria=_uj(o.acceptance_criteria_json) or [],
            result=_uj(o.result_json),
            error=o.error,
            attempts=o.attempts,
            max_attempts=o.max_attempts,
            timeout_seconds=o.timeout_seconds,
            review_required=o.review_required,
            metadata=_uj(o.metadata_json) or {},
            created_at=o.created_at,
            updated_at=o.updated_at,
            started_at=o.started_at,
            completed_at=o.completed_at,
        )

    def list_tasks(self, project_id: Optional[str] = None) -> List[Task]:
        q = self.s.query(TaskORM)
        if project_id:
            q = q.filter(TaskORM.project_id == project_id)
        return [self._task_from(o) for o in q.all()]

    def update_task(self, task: Task) -> None:
        o = self.s.get(TaskORM, task.id)
        if not o:
            return
        o.project_id = task.project_id
        o.title = task.title
        o.description = task.description
        o.status = task.status.value
        o.required_capabilities_json = _j(sorted(task.required_capabilities))
        o.priority = task.priority.value
        o.dependencies_json = _j(task.dependencies)
        o.assigned_agent_id = task.assigned_agent_id
        o.acceptance_criteria_json = _j(task.acceptance_criteria)
        o.result_json = _j(task.result)
        o.error = task.error
        o.attempts = task.attempts
        o.max_attempts = task.max_attempts
        o.timeout_seconds = task.timeout_seconds
        o.review_required = task.review_required
        o.metadata_json = _j(task.metadata)
        o.updated_at = task.updated_at
        o.started_at = task.started_at
        o.completed_at = task.completed_at
        self.s.commit()

    def claim_task(self, tid: str) -> bool:
        """Atomically claim a task for execution. Returns True if claimed."""
        stmt = sa_update(TaskORM).where(
            TaskORM.id == tid,
            TaskORM.status != "running",
        ).values(status="running")
        res = self.s.execute(stmt)
        self.s.commit()
        return (res.rowcount or 0) > 0

    def delete_task(self, tid: str) -> None:
        o = self.s.get(TaskORM, tid)
        if o:
            self.s.delete(o)
            self.s.commit()

    # Agents
    def upsert_agent(self, agent: AgentInfo) -> None:
        o = self.s.get(AgentORM, agent.id)
        if o is None:
            o = AgentORM(id=agent.id)
            self.s.add(o)
        o.name = agent.name
        o.provider = agent.provider
        o.model = agent.model
        o.capabilities_json = _j(sorted(agent.capabilities))
        o.status = agent.status.value
        o.priority = agent.priority
        o.metadata_json = _j(agent.metadata)
        o.max_concurrent = agent.max_concurrent
        o.cost_limit = agent.cost_limit
        o.permissions_json = _j(sorted(agent.permissions))
        o.allowed_paths_json = _j(sorted(agent.allowed_paths))
        o.allowed_commands_json = _j(sorted(agent.allowed_commands))
        self.s.commit()

    def get_agent(self, aid: str) -> Optional[AgentInfo]:
        o = self.s.get(AgentORM, aid)
        if not o:
            return None
        return self._agent_from(o)

    def _agent_from(self, o) -> AgentInfo:
        from ..core.enums import AgentStatus

        return AgentInfo(
            id=o.id,
            name=o.name,
            provider=o.provider,
            model=o.model,
            capabilities=set(_uj(o.capabilities_json) or []),
            status=AgentStatus(o.status),
            priority=o.priority,
            metadata=_uj(o.metadata_json) or {},
            max_concurrent=o.max_concurrent,
            cost_limit=o.cost_limit,
            permissions=set(_uj(o.permissions_json) or []),
            allowed_paths=set(_uj(o.allowed_paths_json) or []),
            allowed_commands=set(_uj(o.allowed_commands_json) or []),
        )

    def list_agents(self) -> List[AgentInfo]:
        return [self._agent_from(o) for o in self.s.query(AgentORM).all()]

    def delete_agent(self, aid: str) -> None:
        o = self.s.get(AgentORM, aid)
        if o:
            self.s.delete(o)
            self.s.commit()

    # Executions
    def create_execution(self, ex: ExecutionRecord) -> ExecutionRecord:
        o = ExecutionORM(
            id=ex.id,
            task_id=ex.task_id,
            agent_id=ex.agent_id,
            status=ex.status.value,
            started_at=ex.started_at,
            completed_at=ex.completed_at,
            output_json=_j(ex.output),
            error=ex.error,
            usage_json=_j(ex.usage),
            cost=ex.cost,
            attempt=ex.attempt,
        )
        self.s.add(o)
        self.s.commit()
        return ex

    def update_execution(self, ex: ExecutionRecord) -> None:
        o = self.s.get(ExecutionORM, ex.id)
        if not o:
            return
        o.status = ex.status.value
        o.started_at = ex.started_at
        o.completed_at = ex.completed_at
        o.output_json = _j(ex.output)
        o.error = ex.error
        o.usage_json = _j(ex.usage)
        o.cost = ex.cost
        o.attempt = ex.attempt
        self.s.commit()

    def get_execution(self, eid: str) -> Optional[ExecutionRecord]:
        o = self.s.get(ExecutionORM, eid)
        if not o:
            return None
        return self._exec_from(o)

    def _exec_from(self, o) -> ExecutionRecord:
        from ..core.enums import ExecutionStatus

        return ExecutionRecord(
            id=o.id,
            task_id=o.task_id,
            agent_id=o.agent_id,
            status=ExecutionStatus(o.status),
            started_at=o.started_at,
            completed_at=o.completed_at,
            output=_uj(o.output_json),
            error=o.error,
            usage=_uj(o.usage_json) or {},
            cost=o.cost,
            attempt=o.attempt,
        )

    def list_executions(self, task_id: Optional[str] = None) -> List[ExecutionRecord]:
        q = self.s.query(ExecutionORM)
        if task_id:
            q = q.filter(ExecutionORM.task_id == task_id)
        return [self._exec_from(o) for o in q.all()]

    # Messages
    def create_message(self, m: Message) -> Message:
        o = MessageORM(
            id=m.id,
            project_id=m.project_id,
            sender_id=m.sender_id,
            recipient_id=m.recipient_id,
            task_id=m.task_id,
            type=m.type.value,
            content_json=_j(m.content),
            created_at=m.created_at,
            read=m.read,
        )
        self.s.add(o)
        self.s.commit()
        return m

    def list_messages(self, project_id: Optional[str] = None, recipient_id: Optional[str] = None) -> List[Message]:
        q = self.s.query(MessageORM)
        if project_id:
            q = q.filter(MessageORM.project_id == project_id)
        if recipient_id:
            q = q.filter(MessageORM.recipient_id == recipient_id)
        return [self._msg_from(o) for o in q.order_by(MessageORM.created_at).all()]

    def _msg_from(self, o) -> Message:
        from ..core.enums import MessageType

        return Message(
            id=o.id,
            project_id=o.project_id,
            sender_id=o.sender_id,
            recipient_id=o.recipient_id,
            task_id=o.task_id,
            type=MessageType(o.type),
            content=_uj(o.content_json) or {},
            created_at=o.created_at,
            read=o.read,
        )

    def mark_message_read(self, mid: str) -> None:
        o = self.s.get(MessageORM, mid)
        if o:
            o.read = True
            self.s.commit()

    # Reviews
    def create_review(self, r: Review) -> Review:
        o = ReviewORM(
            id=r.id,
            task_id=r.task_id,
            reviewer_agent_id=r.reviewer_agent_id,
            verdict=r.verdict.value,
            comments=r.comments,
            issues_json=_j(r.issues),
            created_at=r.created_at,
        )
        self.s.add(o)
        self.s.commit()
        return r

    def list_reviews(self, task_id: Optional[str] = None) -> List[Review]:
        q = self.s.query(ReviewORM)
        if task_id:
            q = q.filter(ReviewORM.task_id == task_id)
        out = []
        for o in q.all():
            from ..core.enums import ReviewVerdict

            out.append(
                Review(
                    id=o.id,
                    task_id=o.task_id,
                    reviewer_agent_id=o.reviewer_agent_id,
                    verdict=ReviewVerdict(o.verdict),
                    comments=o.comments,
                    issues=_uj(o.issues_json) or [],
                    created_at=o.created_at,
                )
            )
        return out

    # Test results
    def create_test_result(self, t: TestResult) -> TestResult:
        o = TestResultORM(
            id=t.id,
            project_id=t.project_id,
            task_id=t.task_id,
            name=t.name,
            passed=t.passed,
            output=t.output,
            duration_seconds=t.duration_seconds,
            created_at=t.created_at,
        )
        self.s.add(o)
        self.s.commit()
        return t

    def list_test_results(self, project_id: Optional[str] = None) -> List[TestResult]:
        q = self.s.query(TestResultORM)
        if project_id:
            q = q.filter(TestResultORM.project_id == project_id)
        return [
            TestResult(
                id=o.id,
                project_id=o.project_id,
                task_id=o.task_id,
                name=o.name,
                passed=o.passed,
                output=o.output,
                duration_seconds=o.duration_seconds,
                created_at=o.created_at,
            )
            for o in q.all()
        ]

    # Checkpoints
    def create_checkpoint(self, c: Checkpoint) -> Checkpoint:
        o = CheckpointORM(
            id=c.id,
            project_id=c.project_id,
            task_id=c.task_id,
            type=c.type.value,
            state_json=_j(c.state),
            created_at=c.created_at,
        )
        self.s.add(o)
        self.s.commit()
        return c

    def list_checkpoints(self, project_id: Optional[str] = None) -> List[Checkpoint]:
        q = self.s.query(CheckpointORM)
        if project_id:
            q = q.filter(CheckpointORM.project_id == project_id)
        from ..core.enums import CheckpointType

        return [
            Checkpoint(
                id=o.id,
                project_id=o.project_id,
                task_id=o.task_id,
                type=CheckpointType(o.type),
                state=_uj(o.state_json) or {},
                created_at=o.created_at,
            )
            for o in q.order_by(CheckpointORM.created_at).all()
        ]

    # Decisions
    def create_decision(self, d: Decision) -> Decision:
        o = DecisionORM(
            id=d.id,
            project_id=d.project_id,
            title=d.title,
            description=d.description,
            made_by=d.made_by,
            created_at=d.created_at,
        )
        self.s.add(o)
        self.s.commit()
        return d

    def list_decisions(self, project_id: Optional[str] = None) -> List[Decision]:
        q = self.s.query(DecisionORM)
        if project_id:
            q = q.filter(DecisionORM.project_id == project_id)
        return [
            Decision(
                id=o.id,
                project_id=o.project_id,
                title=o.title,
                description=o.description,
                made_by=o.made_by,
                created_at=o.created_at,
            )
            for o in q.all()
        ]

    # Git commits
    def create_git_commit(self, g: GitCommitRecord) -> GitCommitRecord:
        o = GitCommitORM(
            id=g.id,
            project_id=g.project_id,
            task_id=g.task_id,
            commit_hash=g.commit_hash,
            message=g.message,
            author=g.author,
            created_at=g.created_at,
        )
        self.s.add(o)
        self.s.commit()
        return g

    def list_git_commits(self, project_id: Optional[str] = None) -> List[GitCommitRecord]:
        q = self.s.query(GitCommitORM)
        if project_id:
            q = q.filter(GitCommitORM.project_id == project_id)
        return [
            GitCommitRecord(
                id=o.id,
                project_id=o.project_id,
                task_id=o.task_id,
                commit_hash=o.commit_hash,
                message=o.message,
                author=o.author,
                created_at=o.created_at,
            )
            for o in q.all()
        ]

    # Assignments
    def create_assignment(self, task_id: str, agent_id: str) -> str:
        aid = _new_id("asg_")
        o = AssignmentORM(id=aid, task_id=task_id, agent_id=agent_id)
        self.s.add(o)
        self.s.commit()
        return aid

    def get_task_assignee(self, task_id: str) -> Optional[str]:
        o = self.s.query(AssignmentORM).filter(AssignmentORM.task_id == task_id).order_by(AssignmentORM.assigned_at.desc()).first()
        if o is None:
            return None
        return o.agent_id

    # Audit
    def audit(self, action: str, actor: str = "system", project_id: Optional[str] = None, details: Optional[Dict[str, Any]] = None) -> None:
        o = AuditLogORM(
            id=_new_id("aud_"),
            project_id=project_id,
            actor=actor,
            action=action,
            details_json=_j(details or {}),
        )
        self.s.add(o)
        self.s.commit()

    def list_audit(self, project_id: Optional[str] = None) -> List[Dict[str, Any]]:
        q = self.s.query(AuditLogORM)
        if project_id:
            q = q.filter(AuditLogORM.project_id == project_id)
        return [
            {
                "id": o.id,
                "project_id": o.project_id,
                "actor": o.actor,
                "action": o.action,
                "details": _uj(o.details_json) or {},
                "created_at": o.created_at.isoformat() if o.created_at else None,
            }
            for o in q.order_by(AuditLogORM.created_at).all()
        ]
