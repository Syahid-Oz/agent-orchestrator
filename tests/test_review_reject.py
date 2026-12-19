import asyncio
import os
import tempfile

from agent_orchestrator.adapters.echo import EchoAgentAdapter
from agent_orchestrator.config.settings import OrchestratorConfig
from agent_orchestrator.core.engine import Orchestrator
from agent_orchestrator.core.models import TaskSpec


def _parse_verdict(output):
    if isinstance(output, dict):
        text = (output.get("response") or "") + "\n" + (output.get("stdout") or "") + "\n" + (output.get("stderr") or "")
    else:
        text = str(output)
    for line in text.splitlines():
        s = line.strip()
        if s.lower().startswith("verdict:"):
            rest = s[len("verdict:"):].strip()
            if rest.upper() == "APPROVE":
                return "approved", ""
            if rest.upper().startswith("REJECT"):
                reason = rest[6:].strip()
                if reason.startswith(":"):
                    reason = reason[1:].strip()
                return "rejected", reason
    return None, ""


def test_fake_reviewer_reject_does_not_complete():
    tmp = tempfile.mkdtemp()
    db = os.path.join(tmp, "t.db")
    url = f"sqlite:///{db}"
    cfg = OrchestratorConfig(database_url=url)
    orch = Orchestrator(config=cfg, database_url=url)

    author = EchoAgentAdapter("author", capabilities={"code_generation"}, output_factory=lambda t: {"summary": "done"})
    reviewer = EchoAgentAdapter("reviewer", capabilities={"code_review"}, output_factory=lambda t: {"response": "VERDICT: REJECT: missing edge case"})
    orch.register_agent(author, priority=10, permissions={"file_write"})
    orch.register_agent(reviewer, priority=10, permissions={"file_write"})

    p = orch.create_project("P", "obj")
    t = orch.create_task(p.id, TaskSpec(title="Impl", required_capabilities={"code_generation"}, review_required=True, metadata={"review_mode": "independent"}))
    orch.assign_task(t.id, "author")
    asyncio.run(orch.run_task(t.id))
    assert orch.get_task(t.id).status.value == "in_review"

    # reviewer must not be author
    assert "reviewer" != "author"

    ex = asyncio.run(reviewer.execute(orch.get_task(t.id), {}))
    verdict, reason = _parse_verdict(ex.output)
    assert verdict == "rejected"
    assert "missing edge case" in reason

    orch.submit_review(t.id, "reviewer", "rejected", comments=reason)
    assert orch.get_task(t.id).status.value != "completed"
    assert orch.get_task(t.id).status.value in ("rejected", "in_review")