from __future__ import annotations
import re
from typing import Any
from agents_for_everything.runner import AgentExecutionHelper, BaseAgentImplementation

_PRIORITY = {"urgent": 1, "action_required": 2, "fyi": 3, "newsletter": 4}
_ALIASES = {"action": "action_required", "action-required": "action_required", "info": "fyi", "informational": "fyi",
            "marketing": "newsletter", "promotion": "newsletter", "promo": "newsletter", "spam": "newsletter"}
# "Not urgent: ..." must not count as urgent.
_URGENT = re.compile(r"(?<!not )\b(urgent|asap|outage|deadline today)\b", re.I)


def _label(value: Any) -> str:
    raw = str(value or "").strip().lower().replace(" ", "_")
    raw = _ALIASES.get(raw, raw)
    return raw if raw in _PRIORITY else "fyi"


def _entry(mail: dict[str, Any], label: str) -> dict[str, Any]:
    return {"id": str(mail.get("id", "")), "subject": str(mail.get("subject", "")), "label": label, "priority": _PRIORITY[label]}


def _result(triaged: list[dict[str, Any]]) -> dict[str, Any]:
    triaged.sort(key=lambda x: x["priority"])
    return {"triaged": triaged, "urgent_count": sum(1 for t in triaged if t["label"] == "urgent")}


class InboxTriagerAgent(BaseAgentImplementation):
    def run(self, input_data: dict[str, Any], runner: AgentExecutionHelper) -> dict[str, Any]:
        emails = [m for m in input_data.get("emails", []) if isinstance(m, dict)]
        if runner.provider.config.name != "mock":
            out = runner.complete({"emails": emails})
            got = [t for t in out.get("triaged") or [] if isinstance(t, dict)]
            by_id = {str(t.get("id")): t for t in got if t.get("id") is not None}
            triaged = []
            # One entry per input email: the model only chooses the label; ids, subjects,
            # priorities and the urgent count come from the input and from code.
            for idx, mail in enumerate(emails):
                pick = by_id.get(str(mail.get("id", "")))
                if pick is None and idx < len(got) and got[idx].get("id") in (None, ""):
                    pick = got[idx]  # the model gave no ids: match by position
                # An email the model didn't label gets a person's attention rather than "fyi".
                triaged.append(_entry(mail, _label(pick.get("label")) if pick else "action_required"))
            return _result(triaged)
        triaged = []
        for mail in emails:
            txt = f"{mail.get('subject', '')} {mail.get('body', '')}".lower()
            if "unsubscribe" in txt:
                label = "newsletter"
            elif _URGENT.search(txt):
                label = "urgent"
            elif "?" in txt or "please" in txt:
                label = "action_required"
            else:
                label = "fyi"
            triaged.append(_entry(mail, label))
        return _result(triaged)
