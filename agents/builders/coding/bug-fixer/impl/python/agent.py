from __future__ import annotations
from typing import Any
from agents_for_everything.runner import AgentExecutionHelper, BaseAgentImplementation


class BugFixerAgent(BaseAgentImplementation):
    def run(self, input_data: dict[str, Any], runner: AgentExecutionHelper) -> dict[str, Any]:
        issue, code = str(input_data["issue"]), str(input_data["code"])
        if runner.provider.config.name != "mock":
            out = runner.complete({"issue": issue, "code": code})
            patch = str(out.get("patch") or "").strip() or code
            root_cause = str(out.get("root_cause") or "").strip() or f"Diagnosed: {issue}"
        else:
            patch = code.replace("eval(", "ast.literal_eval(")
            root_cause = f"Diagnosed: {issue}"
        # The model never grades its own fix: the reviewer subagent decides review_passed.
        runner.call_agent("coding/test-writer", {"code": patch})
        rev = runner.call_agent("coding/code-reviewer", {"diff": patch})
        return {"root_cause": root_cause, "patch": patch, "review_passed": bool(rev.get("approved", False))}
