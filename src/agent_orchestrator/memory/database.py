"""Database setup and ORM models."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    create_engine,
    inspect,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker
from sqlalchemy.types import TypeDecorator


class UTCDatetime(TypeDecorator):
    impl = DateTime
    cache_ok = True
    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if getattr(value, "tzinfo", None) is not None:
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        return value
    def process_result_value(self, value, dialect):
        if value is None:
            return None
        if getattr(value, "tzinfo", None) is None:
            return value.replace(tzinfo=timezone.utc)
        return value

class Base(DeclarativeBase):
    pass


class ProjectORM(Base):
    __tablename__ = "projects"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(256))
    objective: Mapped[str] = mapped_column(Text, default="")
    description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(32), default="active")
    config_json: Mapped[Optional[str]] = mapped_column(Text, default=None)
    metadata_json: Mapped[Optional[str]] = mapped_column(Text, default=None)
    created_at: Mapped[datetime] = mapped_column(UTCDatetime, default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(UTCDatetime, default=lambda: datetime.now(timezone.utc))


class TaskORM(Base):
    __tablename__ = "tasks"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    project_id: Mapped[str] = mapped_column(String(64), ForeignKey("projects.id"))
    title: Mapped[str] = mapped_column(String(512))
    description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(32), default="pending")
    required_capabilities_json: Mapped[Optional[str]] = mapped_column(Text, default=None)
    priority: Mapped[str] = mapped_column(String(16), default="normal")
    dependencies_json: Mapped[Optional[str]] = mapped_column(Text, default=None)
    assigned_agent_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    acceptance_criteria_json: Mapped[Optional[str]] = mapped_column(Text, default=None)
    result_json: Mapped[Optional[str]] = mapped_column(Text, default=None)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    timeout_seconds: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    review_required: Mapped[bool] = mapped_column(Boolean, default=True)
    metadata_json: Mapped[Optional[str]] = mapped_column(Text, default=None)
    created_at: Mapped[datetime] = mapped_column(UTCDatetime, default=lambda: datetime.now(timezone.utc))
    updated_at: Mapped[datetime] = mapped_column(UTCDatetime, default=lambda: datetime.now(timezone.utc))
    started_at: Mapped[Optional[datetime]] = mapped_column(UTCDatetime, nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(UTCDatetime, nullable=True)


class AgentORM(Base):
    __tablename__ = "agents"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(256))
    provider: Mapped[str] = mapped_column(String(128))
    model: Mapped[str] = mapped_column(String(128), default="")
    capabilities_json: Mapped[Optional[str]] = mapped_column(Text, default=None)
    status: Mapped[str] = mapped_column(String(32), default="available")
    priority: Mapped[int] = mapped_column(Integer, default=50)
    metadata_json: Mapped[Optional[str]] = mapped_column(Text, default=None)
    max_concurrent: Mapped[int] = mapped_column(Integer, default=1)
    cost_limit: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    permissions_json: Mapped[Optional[str]] = mapped_column(Text, default=None)
    allowed_paths_json: Mapped[Optional[str]] = mapped_column(Text, default=None)
    allowed_commands_json: Mapped[Optional[str]] = mapped_column(Text, default=None)


class AssignmentORM(Base):
    __tablename__ = "assignments"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(64), ForeignKey("tasks.id"))
    agent_id: Mapped[str] = mapped_column(String(64), ForeignKey("agents.id"))
    assigned_at: Mapped[datetime] = mapped_column(UTCDatetime, default=lambda: datetime.now(timezone.utc))
    unassigned_at: Mapped[Optional[datetime]] = mapped_column(UTCDatetime, nullable=True)


class ExecutionORM(Base):
    __tablename__ = "executions"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(64), ForeignKey("tasks.id"))
    agent_id: Mapped[str] = mapped_column(String(64), ForeignKey("agents.id"))
    status: Mapped[str] = mapped_column(String(32), default="queued")
    started_at: Mapped[Optional[datetime]] = mapped_column(UTCDatetime, nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(UTCDatetime, nullable=True)
    output_json: Mapped[Optional[str]] = mapped_column(Text, default=None)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    usage_json: Mapped[Optional[str]] = mapped_column(Text, default=None)
    cost: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    attempt: Mapped[int] = mapped_column(Integer, default=1)


class MessageORM(Base):
    __tablename__ = "messages"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    project_id: Mapped[str] = mapped_column(String(64), ForeignKey("projects.id"))
    sender_id: Mapped[str] = mapped_column(String(64))
    recipient_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    task_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    type: Mapped[str] = mapped_column(String(32), default="notification")
    content_json: Mapped[Optional[str]] = mapped_column(Text, default=None)
    created_at: Mapped[datetime] = mapped_column(UTCDatetime, default=lambda: datetime.now(timezone.utc))
    read: Mapped[bool] = mapped_column(Boolean, default=False)


class ReviewORM(Base):
    __tablename__ = "reviews"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(64), ForeignKey("tasks.id"))
    reviewer_agent_id: Mapped[str] = mapped_column(String(64))
    verdict: Mapped[str] = mapped_column(String(32))
    comments: Mapped[str] = mapped_column(Text, default="")
    issues_json: Mapped[Optional[str]] = mapped_column(Text, default=None)
    created_at: Mapped[datetime] = mapped_column(UTCDatetime, default=lambda: datetime.now(timezone.utc))


class TestResultORM(Base):
    __tablename__ = "test_results"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    project_id: Mapped[str] = mapped_column(String(64), ForeignKey("projects.id"))
    task_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    name: Mapped[str] = mapped_column(String(512))
    passed: Mapped[bool] = mapped_column(Boolean)
    output: Mapped[str] = mapped_column(Text, default="")
    duration_seconds: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDatetime, default=lambda: datetime.now(timezone.utc))


class CheckpointORM(Base):
    __tablename__ = "checkpoints"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    project_id: Mapped[str] = mapped_column(String(64), ForeignKey("projects.id"))
    task_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    type: Mapped[str] = mapped_column(String(32), default="auto")
    state_json: Mapped[Optional[str]] = mapped_column(Text, default=None)
    created_at: Mapped[datetime] = mapped_column(UTCDatetime, default=lambda: datetime.now(timezone.utc))


class DecisionORM(Base):
    __tablename__ = "decisions"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    project_id: Mapped[str] = mapped_column(String(64), ForeignKey("projects.id"))
    title: Mapped[str] = mapped_column(String(512))
    description: Mapped[str] = mapped_column(Text, default="")
    made_by: Mapped[str] = mapped_column(String(128), default="orchestrator")
    created_at: Mapped[datetime] = mapped_column(UTCDatetime, default=lambda: datetime.now(timezone.utc))


class GitCommitORM(Base):
    __tablename__ = "git_commits"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    project_id: Mapped[str] = mapped_column(String(64), ForeignKey("projects.id"))
    task_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    commit_hash: Mapped[str] = mapped_column(String(64))
    message: Mapped[str] = mapped_column(Text, default="")
    author: Mapped[str] = mapped_column(String(256), default="")
    created_at: Mapped[datetime] = mapped_column(UTCDatetime, default=lambda: datetime.now(timezone.utc))


class AuditLogORM(Base):
    __tablename__ = "audit_log"
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    project_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    actor: Mapped[str] = mapped_column(String(128), default="system")
    action: Mapped[str] = mapped_column(String(256))
    details_json: Mapped[Optional[str]] = mapped_column(Text, default=None)
    created_at: Mapped[datetime] = mapped_column(UTCDatetime, default=lambda: datetime.now(timezone.utc))


def make_engine(url: str, echo: bool = False):
    return create_engine(url, echo=echo, future=True)


def make_session_factory(engine):
    return sessionmaker(bind=engine, expire_on_commit=False)


def migrate(engine):
    """Lightweight migration: add new columns if missing."""
    insp = inspect(engine)
    try:
        cols = [c["name"] for c in insp.get_columns("agents")]
    except Exception:
        return
    with engine.begin() as conn:
        if "permissions_json" not in cols:
            conn.exec_driver_sql("ALTER TABLE agents ADD COLUMN permissions_json TEXT")
        if "allowed_paths_json" not in cols:
            conn.exec_driver_sql("ALTER TABLE agents ADD COLUMN allowed_paths_json TEXT")
        if "allowed_commands_json" not in cols:
            conn.exec_driver_sql("ALTER TABLE agents ADD COLUMN allowed_commands_json TEXT")
