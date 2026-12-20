# Agent Orchestrator

**Alpha.** This project is in early development. APIs and storage schemas may change.

A provider-agnostic autonomous AI agent orchestration platform. Coordinates multiple
AI agents (pluggable workers) to complete software projects. The orchestrator owns
project state, task management, execution, persistent memory, recovery, and
completion verification. AI agents are replaceable execution workers.

## Features

- Modular architecture: core engine, registry, adapters, scheduler, dependency manager,
  persistent memory, communication, monitor, review, git, MCP, config, logging.
- Universal agent adapter interface (MCP, CLI, HTTP, SDK, local models, plugins).
- Two example adapters: `EchoAgentAdapter` and `ShellAgentAdapter`.
- SQLite persistence (PostgreSQL via SQLAlchemy and `ORCH_DATABASE_URL`).
- Async concurrent task execution with dependency ordering.
- Agent-to-agent messages through the orchestrator.
- Task review and project verification.
- Interrupted task recovery.
- Git integration.
- MCP server with orchestration tools.
- Pydantic settings + JSON config.

## Installation

```bash
cd agent-orchestrator
python -m pip install -e .
# dev deps
python -m pip install -e ".[dev]"
# optional postgres driver
python -m pip install -e ".[postgres]"
```

Dependencies: Python 3.11+, pydantic, pydantic-settings, sqlalchemy, mcp, gitpython, pytest.

## Quick start

```python
import asyncio
from agent_orchestrator.adapters.echo import EchoAgentAdapter
from agent_orchestrator.config.settings import OrchestratorConfig
from agent_orchestrator.core.engine import Orchestrator
from agent_orchestrator.core.models import TaskSpec

cfg = OrchestratorConfig(database_url="sqlite:///./demo.db")
orch = Orchestrator(config=cfg, database_url="sqlite:///./demo.db")
orch.register_agent(EchoAgentAdapter("echo1", capabilities={"code_generation"}), priority=10)

project = orch.create_project("Demo", "Build a thing")
task = orch.create_task(project.id, TaskSpec(title="Implement feature", required_capabilities={"code_generation"}))
orch.assign_task(task.id)
asyncio.run(orch.run_task(task.id))
print(orch.verify_project(project.id))
```

## Running tests

```bash
python -m pytest -q
```

PostgreSQL tests run only when `ORCH_TEST_POSTGRES_URL` is set:

```bash
ORCH_TEST_POSTGRES_URL="postgresql+psycopg2://user:pass@host:5432/db" python -m pytest -q
```

## MCP server

```bash
python -m agent_orchestrator.mcp.server
# or
python -c "from agent_orchestrator.mcp.server import main; main()"
```

Environment: `ORCH_DATABASE_URL` overrides the SQLite URL.

## Configuration

See `examples/config.json`. Load with `OrchestratorConfig.from_file(path)`.

```json
{
  "database_url": "sqlite:///./orchestrator.db",
  "max_concurrent_tasks": 4,
  "default_task_timeout": 300,
  "agents": {
    "echo1": {"enabled": true, "priority": 10, "max_concurrent": 2}
  }
}
```

## Architecture

See `docs/architecture.md`.

## Writing a new adapter

Subclass `AgentAdapter` and implement `capabilities`, `health_check`, `execute`,
`get_status`, `get_output`, `cancel`. Register with `orchestrator.register_agent`.

## Known Limitations

- Guards (permissions, file access, shell safety) are application-level. They are
  not a full OS sandbox.
- The Docker sandbox shares the host kernel. It is not a complete isolation
  boundary against a malicious host kernel or Docker daemon.
- The HTTP adapter was tested only against a mock server.
- MCP authentication is opt-in for stdio deployments.
- Postgres tests skip unless `ORCH_TEST_POSTGRES_URL` is set.
- Cancel on a stale worker is best-effort; a real subprocess may keep running.
- Real-AI use so far: Codex on one small task, with the reviewer being the same
  model.
- This project is not for untrusted agents.
- The web UI is read-only, local-only, and redacts secrets on a best-effort basis; the auth token is shown once at startup.

## License

MIT. See `LICENSE`.
