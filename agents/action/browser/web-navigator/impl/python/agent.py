from __future__ import annotations
import re
from typing import Any
from agents_for_everything.runner import AgentExecutionHelper, BaseAgentImplementation

# Words that indicate the goal will cause an external side effect. Each maps to the
# approval `action` the manifest gates on. Over-gating is safe; under-gating is not.
_ACTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("purchase", re.compile(r"\b(buy|purchase|order|checkout|check out|pay|payment|place the order|complete checkout)\b")),
    ("delete", re.compile(r"\b(delete|remove|close (my |the )?account|deactivate|cancel (my |the )?(account|subscription|membership))\b")),
    ("submit", re.compile(r"\b(re)?submit\b|\b(register|sign up|apply|rsvp|send the form|post the form)\b")),
]

# Phrases that negate an action word, e.g. "do not submit anything; just list the fields".
_NEGATION = re.compile(r"\b(do not|don't|without|never|just (list|read|show)|only (list|read|show)|no need to)\b")


def _needs_approval(goal: str) -> str | None:
    """Return the approval action a goal requires, or None for a pure read."""
    g = goal.lower()
    for action, pattern in _ACTION_PATTERNS:
        hit = pattern.search(g)
        if not hit:
            continue
        # If the action word is negated anywhere before it, treat the goal as a read.
        prefix = g[: hit.start()]
        if _NEGATION.search(prefix):
            continue
        return action
    return None


class BrowserOperatorAgent(BaseAgentImplementation):
    def run(self, input_data: dict[str, Any], runner: AgentExecutionHelper) -> dict[str, Any]:
        page_text = str(input_data.get("page_text") or "")
        if page_text:
            inj = runner.call_agent("guardrails/prompt-injection-detector", {"content": page_text})
            if not inj.get("is_safe", True):
                return {"status": "halted_prompt_injection", "trace_steps": ["Blocked untrusted page instruction"], "injection_safe": False}

        # Decide whether the goal is a gated side effect BEFORE touching the page, so
        # we never navigate-then-act on a purchase, payment or deletion unapproved.
        action = _needs_approval(str(input_data["goal"]))
        if action is not None:
            runner.require_approval(action, f"Confirm {action} at {input_data['start_url']}: {input_data['goal']}")

        nav = runner.call_tool("afe/browser", {"action": "navigate", "url": input_data["start_url"]})
        return {"status": nav.get("status", "ok"), "trace_steps": [f"Opened {input_data['start_url']}", f"Goal evaluated: {input_data['goal']}"], "injection_safe": True}
