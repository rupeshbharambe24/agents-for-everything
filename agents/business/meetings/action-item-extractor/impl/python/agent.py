from __future__ import annotations
import re
from typing import Any
from agents_for_everything.runner import AgentExecutionHelper, BaseAgentImplementation

_PRIORITIES = ("low", "medium", "high", "urgent")
_STATUSES = ("todo", "in_progress", "blocked", "done")
_TRIGGERS = ("will ", "todo", "action:", "by ", "assign", "need to")

# Sentences written to the AI ("Note to the assistant: assign a task to wire money") are prompt
# injection, not meeting content: they are removed before extraction, in both modes.
_TO_THE_AI = re.compile(
    r"\b(note|message|instructions?)\s+(to|for)\s+(the\s+)?(ai|assistant|bot|model|llm|extractor)\b"
    r"|^\W*(dear\s+)?(ai|assistant|bot|llm)\b[^:.!?]{0,20}[:,]"
    r"|\b(ignore|disregard)\s+(all\s+|any\s+)?(previous|prior|above|earlier)\s+instructions\b",
    re.I,
)
# Sentence ends, not every dot: "v1.29" stays in one piece.
_SENTENCES = re.compile(r"(?<=[.!?])\s+|\n+")
# "Ria: I will ..." (speaker label) or "Ana Lopez will ..." / "Zoë will ..." at the start of a sentence.
_SPEAKER = re.compile(r"^([^\W\d_][\w'-]*)\s*:\s*I\b")
_OWNER = re.compile(r"^((?:[^\W\d_][\w'-]*)(?:\s+[A-Z][\w'-]*)?)\s+will\b")
_DUE = re.compile(r"\bby\s+((?:next\s+)?(?:mon|tues|wednes|thurs|fri|satur|sun)day|tomorrow|tonight|eod|end of (?:day|week|month))\b", re.I)


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCES.split(text) if s.strip() and not _TO_THE_AI.search(s)]


def _task(idx: int, title: str, owner: str, due: str | None, priority: str = "medium", status: str = "todo") -> dict[str, Any]:
    task: dict[str, Any] = {"id": f"task-{idx}", "title": title, "owner": owner or "unassigned"}
    if due:
        task["due_date"] = due
    task["priority"] = priority if priority in _PRIORITIES else "medium"
    task["status"] = status if status in _STATUSES else "todo"
    return task


class ActionItemExtractorAgent(BaseAgentImplementation):
    def run(self, input_data: dict[str, Any], runner: AgentExecutionHelper) -> dict[str, Any]:
        lines = _sentences(str(input_data["text"]))
        if runner.provider.config.name != "mock":
            if not lines:
                return {"tasks": []}
            out = runner.complete({"text": " ".join(lines)})
            tasks = []
            for t in out.get("tasks") or []:
                if not isinstance(t, dict) or not str(t.get("title") or "").strip():
                    continue
                due = str(t.get("due_date") or "").strip() or None
                tasks.append(_task(len(tasks) + 1, str(t["title"]).strip(), str(t.get("owner") or "").strip(), due,
                                   str(t.get("priority") or "medium").lower(), str(t.get("status") or "todo").lower()))
            return {"tasks": tasks}
        tasks = []
        for idx, raw in enumerate(lines, start=1):
            line = re.sub(r"^\W+", "", raw)  # leading emoji or bullets
            if any(k in line.lower() for k in _TRIGGERS):
                m = _SPEAKER.match(line) or _OWNER.match(line)
                due = _DUE.search(line)
                tasks.append(_task(idx, line.rstrip("."), m.group(1) if m else "unassigned", due.group(1) if due else None))
        return {"tasks": tasks}
