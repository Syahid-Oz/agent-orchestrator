import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from agent_orchestrator.adapters.echo import EchoAgentAdapter
from agent_orchestrator.config.settings import OrchestratorConfig
from agent_orchestrator.core.engine import Orchestrator


def main():
    url = os.environ["ORCH_DATABASE_URL"]
    task_id = os.environ["ORCH_TASK_ID"]
    orch = Orchestrator(config=OrchestratorConfig(database_url=url), database_url=url)
    adapter = EchoAgentAdapter("a", capabilities={"code_generation"}, delay=0.5)
    orch.register_agent(adapter, priority=10, permissions={"file_write"})
    try:
        ex = asyncio.run(orch.run_task(task_id))
        print(f"RESULT:{ex.status.value}")
    except Exception as e:
        print(f"ERROR:{type(e).__name__}:{e}")


if __name__ == "__main__":
    main()
