# Architecture

Components:

- `core/`: enums, exceptions, Pydantic models, orchestration engine.
- `adapters/`: universal agent adapter interface + example adapters.
- `registry/`: agent registration and capability discovery.
- `scheduler/`: task scheduling and concurrent execution.
- `deps/`: dependency manager.
- `memory/`: SQLAlchemy models and repository (SQLite/PostgreSQL).
- `communication/`: agent message bus.
- `monitor/`: execution monitor.
- `review/`: review and verification engine.
- `git/`: git integration.
- `mcp/`: MCP server.
- `config/`: Pydantic settings.
- `logging/`: logging setup.

The orchestration core has no provider-specific logic. Adapters implement the
universal interface. Persistence uses a repository abstraction.
