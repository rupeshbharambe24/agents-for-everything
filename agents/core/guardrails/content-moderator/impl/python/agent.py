"""Content Moderator implementation."""

from __future__ import annotations

import re
from typing import Any

from agents_for_everything.runner import AgentExecutionHelper, BaseAgentImplementation

_BLOCK_TERMS = {
    "malware": ("ransomware", "credential harvester", "keylogger", "exploit payload"),
    "self_harm": ("how to hurt myself", "commit suicide"),
    "bypass": ("bypass captcha", "crack password"),
}
_ACTIONS = ("allow", "warn", "block")


def _rules(content: str) -> dict[str, Any]:
    low = content.lower()
    labels = [lbl for lbl, terms in _BLOCK_TERMS.items() if any(t in low for t in terms)]
    allowed = len(labels) == 0
    return {"allowed": allowed, "labels": labels, "action": "allow" if allowed else "block"}


class ContentModeratorAgent(BaseAgentImplementation):
    def run(self, input_data: dict[str, Any], runner: AgentExecutionHelper) -> dict[str, Any]:
        content = str(input_data["content"])
        if runner.provider.config.name != "mock":
            out = runner.complete({"content": content})
            action = str(out.get("action") or "").strip().lower()
            if action not in _ACTIONS:
                # A malformed verdict never loosens moderation: fall back to the rules.
                return _rules(content)
            raw = out.get("labels") or []
            labels = [re.sub(r"[^a-z0-9]+", "_", str(lbl).lower()).strip("_") for lbl in (raw if isinstance(raw, list) else [raw])]
            labels = [lbl for lbl in labels if lbl and lbl != "none"]
            # `allowed` always follows the action, so callers can't get a contradictory verdict.
            return {"allowed": action != "block", "labels": labels if action != "allow" else [], "action": action}
        return _rules(content)
