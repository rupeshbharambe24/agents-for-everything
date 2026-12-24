from __future__ import annotations
import re
from typing import Any
from agents_for_everything.runner import AgentExecutionHelper, BaseAgentImplementation

# Words that indicate the goal will cause an external side effect, with their inflected
# forms. Each maps to the approval `action` the manifest gates on. Over-gating is safe;
# under-gating is not. Most severe first.
_ACTION_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("purchase", re.compile(
        r"\b(buy|buys|buying|bought|purchas(e|es|ed|ing)|order(s|ed|ing)?|check(s|ed|ing)? ?out|"
        r"pay|pays|paying|paid|payments?)\b")),
    ("delete", re.compile(
        r"\b(delet(e|es|ed|ing)|remov(e|es|ed|ing)|deactivat(e|es|ed|ing)|cancel(s|led|ed|ling|ing)?|"
        r"unsubscrib(e|es|ed|ing)|clos(e|es|ed|ing) (my |the )?account)\b")),
    ("submit", re.compile(
        r"\b(re)?submit(s|ted|ting)?\b|\b(register(s|ed|ing)?|sign(s|ed|ing)? up|appl(y|ies|ied|ying)|"
        r"rsvp(s|ed|ing)?|(send|post) the form)\b")),
]

# The only exemption: an explicit prohibition ("do not", "don't", "dont") separated from the
# action word by whitespace alone, with no other negator anywhere earlier in the goal.
# "Never buy", "without submitting", "do not. buy", "... or not, buy", "can't not buy" and
# "do not hesitate to buy" all still require approval: over-gating is safe, under-gating isn't.
_PROHIBITION = re.compile(r"\b(?:do not|don't|dont)\s+$")
_ANY_NEGATOR = re.compile(r"\b(?:not|never|without|cannot|no|nor)\b|n't\b")


def _negated(goal: str, start: int) -> bool:
    m = _PROHIBITION.search(goal[:start])
    return bool(m) and not _ANY_NEGATOR.search(goal[: m.start()])


def _needs_approval(goal: str) -> str | None:
    """Return the approval action a goal requires, or None for a pure read.

    Every occurrence of every action word is checked, so one negated mention can't hide
    another ("don't buy the cheap one, buy the premium one").
    """
    g = goal.lower()
    for action, pattern in _ACTION_PATTERNS:
        for hit in pattern.finditer(g):
            if not _negated(g, hit.start()):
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
