"""Pydantic domain models."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Set

from pydantic import BaseModel, Field

from .enums import AgentStatus, CheckpointType, ExecutionStatus, MessageType, Priority, TaskStatus


class Capability(BaseModel):
    name: str
    description: str = ""
    level: int = 1


class AgentInfo(BaseModel):
    id: str
    name: str
    provider: str
    model: str = ""
    capabilities: Set[str] = Field(default_factory=set)
    status: AgentStatus = AgentStatus.AVAILABLE
    priority: int = 50
    metadata: Dict[str, Any] = Field(default_factory=dict)
    max_concurrent: int = 1
    cost_limit: Optional[float] = None
    permissions: Set[str] = Field(default_factory=set)
    allowed_paths: Set[str] = Field(default_factory=set)
    allowed_commands: Set[str] = Field(default_factory=set)


class TaskSpec(BaseModel):
    id: Optional[str] = None
    title: str
    description: str = ""
    required_capabilities: Set[str] = Field(default_factory=set)
    priority: Priority = Priority.NORMAL
    dependencies: List[str] = Field(default_factory=list)
    acceptance_criteria: List[str] = Field(default_factory=list)
    estimated_effort: Optional[int] = None
    timeout_seconds: Optional[int] = None
    review_required: bool = True
    metadata: Dict[str, Any] = Field(default_factory=dict)


class Task(BaseModel):
    id: str
    project_id: str
    title: str
    description: str = ""
    status: TaskStatus = TaskStatus.PENDING
    required_capabilities: Set[str] = Field(default_factory=set)
    priority: Priority = Priority.NORMAL
    dependencies: List[str] = Field(default_factory=list)
    assigned_agent_id: Optional[str] = None
    acceptance_criteria: List[str] = Field(default_factory=list)
    result: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    attempts: int = 0
    max_attempts: int = 3
    timeout_seconds: Optional[int] = None
    review_required: bool = True
    metadata: Dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None


class Project(BaseModel):
    id: str
    name: str
    objective: str
    description: str = ""
    status: str = "active"
    config: Dict[str, Any] = Field(default_factory=dict)
    metadata: Dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class ExecutionRecord(BaseModel):
    id: str
    task_id: str
    agent_id: str
    status: ExecutionStatus = ExecutionStatus.QUEUED
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    output: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    usage: Dict[str, Any] = Field(default_factory=dict)
    cost: Optional[float] = None
    attempt: int = 1


class Message(BaseModel):
    id: str
    project_id: str
    sender_id: str  # agent id or "orchestrator" or "user"
    recipient_id: Optional[str] = None
    task_id: Optional[str] = None
    type: MessageType = MessageType.NOTIFICATION
    content: Dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    read: bool = False


class Review(BaseModel):
    id: str
    task_id: str
    reviewer_agent_id: str
    verdict: ReviewVerdict
    comments: str = ""
    issues: List[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class TestResult(BaseModel):
    id: str
    project_id: str
    task_id: Optional[str] = None
    name: str
    passed: bool
    output: str = ""
    duration_seconds: Optional[float] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class Checkpoint(BaseModel):
    id: str
    project_id: str
    task_id: Optional[str] = None
    type: CheckpointType = CheckpointType.AUTO
    state: Dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class Decision(BaseModel):
    id: str
    project_id: str
    title: str
    description: str = ""
    made_by: str = "orchestrator"
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class GitCommitRecord(BaseModel):
    id: str
    project_id: str
    task_id: Optional[str] = None
    commit_hash: str
    message: str
    author: str = ""
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
