"""Configuration system."""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class AgentConfig(BaseModel):
    enabled: bool = True
    priority: int = 50
    model: Optional[str] = None
    cost_limit: Optional[float] = None
    max_concurrent: int = 1
    extra: Dict[str, Any] = Field(default_factory=dict)


class OrchestratorConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ORCH_", env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./orchestrator.db"
    log_level: str = "INFO"
    max_concurrent_tasks: int = 4
    default_task_timeout: int = 300
    default_max_attempts: int = 3
    retry_backoff_base: float = 2.0
    stale_worker_seconds: int = 120
    checkpoint_interval_seconds: int = 60
    git_enabled: bool = True
    review_required_default: bool = True
    cost_limit_total: Optional[float] = None
    agents: Dict[str, AgentConfig] = Field(default_factory=dict)

    @classmethod
    def from_file(cls, path: str) -> "OrchestratorConfig":
        import json

        with open(path) as f:
            data = json.load(f)
        return cls(**data)

    def to_dict(self) -> Dict[str, Any]:
        return self.model_dump()
