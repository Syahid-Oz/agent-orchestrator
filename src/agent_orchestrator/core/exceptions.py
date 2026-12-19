"""Core exception types."""
from __future__ import annotations


class OrchestratorError(Exception):
    """Base exception."""


class NotFoundError(OrchestratorError):
    pass


class ValidationError(OrchestratorError):
    pass


class AgentNotFoundError(NotFoundError):
    pass


class TaskNotFoundError(NotFoundError):
    pass


class ProjectNotFoundError(NotFoundError):
    pass


class CapabilityError(OrchestratorError):
    pass


class ExecutionError(OrchestratorError):
    pass


class TimeoutError(OrchestratorError):
    pass


class DuplicateExecutionError(OrchestratorError):
    pass
