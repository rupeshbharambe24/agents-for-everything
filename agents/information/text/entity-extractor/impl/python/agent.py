from __future__ import annotations
import re
from typing import Any
from agents_for_everything.runner import AgentExecutionHelper, BaseAgentImplementation

_MONTHS = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*"
# Pattern-shaped entities are found by rules in both modes: they are exact and cheap.
_RULES = [
    ("EMAIL", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")),
    ("MONEY", re.compile(r"(?:INR|USD|EUR|GBP|Rs\.?|\$|₹|€|£)\s?\d[\d,]*(?:\.\d+)?")),
    ("PHONE", re.compile(r"(?<![\w+])\+\d{1,3}[\s-]?\d{3,5}[\s-]?\d{3,5}(?:[\s-]?\d{2,5})?\b")),
    ("DATE", re.compile(rf"\b\d{{1,2}}\s+{_MONTHS}\s+\d{{4}}\b|\b{_MONTHS}\s+\d{{1,2}},?\s+\d{{4}}\b", re.I)),
]
_NAME_PAIR = re.compile(r"\b[A-Z][a-z]+\s+[A-Z][a-z]+\b")


def _rule_entities(txt: str) -> list[dict[str, str]]:
    ents = []
    for etype, pat in _RULES:
        ents.extend({"type": etype, "text": m.group(0)} for m in pat.finditer(txt))
    return ents


def _span(txt: str, candidate: str) -> str | None:
    """The exact span of `candidate` in `txt` (case-insensitive), or None if the model made it up."""
    candidate = candidate.strip()
    if not candidate:
        return None
    i = txt.lower().find(candidate.lower())
    return txt[i : i + len(candidate)] if i >= 0 else None


def _merge(*groups: list[dict[str, str]]) -> list[dict[str, str]]:
    seen, out = set(), []
    for group in groups:
        for e in group:
            key = e["text"].lower()
            if key not in seen:
                seen.add(key)
                out.append(e)
    return out


class EntityExtractorAgent(BaseAgentImplementation):
    def run(self, input_data: dict[str, Any], runner: AgentExecutionHelper) -> dict[str, Any]:
        txt = str(input_data["text"])
        if not txt.strip():
            return {"entities": []}
        rules = _rule_entities(txt)
        if runner.provider.config.name != "mock":
            out = runner.complete({"text": txt})
            found = []
            for e in out.get("entities") or []:
                if not isinstance(e, dict):
                    continue
                span = _span(txt, str(e.get("text") or ""))
                if span:
                    etype = re.sub(r"[^A-Z0-9]+", "_", str(e.get("type") or "OTHER").upper()).strip("_") or "OTHER"
                    found.append({"type": etype, "text": span})
            return {"entities": _merge(rules, found)}
        names = [{"type": "PERSON_OR_ORG", "text": m.group(0)} for m in _NAME_PAIR.finditer(txt)]
        return {"entities": _merge(rules, names)}
