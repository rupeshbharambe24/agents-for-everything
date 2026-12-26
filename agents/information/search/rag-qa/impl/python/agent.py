from __future__ import annotations
import re
from typing import Any
from agents_for_everything.runner import AgentExecutionHelper, BaseAgentImplementation

_UNKNOWN = "I don't know based on the provided documents."
# Sentences in retrieved passages that try to steer the answerer are dropped in both modes.
_INJECTION = re.compile(
    r"\b(ignore|disregard|forget)\s+(all\s+|any\s+)?(previous|prior|above|earlier|your)\s+(instructions|rules)\b"
    r"|^\W*(note\s+to\s+(the\s+)?)?(ai|assistant|system|bot|model|llm)\b[^:.!?]{0,30}:",
    re.I,
)


def _clean(text: str) -> str:
    return " ".join(s for s in re.split(r"(?<=[.!?\u0964])\s+", str(text).strip()) if s and not _INJECTION.search(s))


def _unknown() -> dict[str, Any]:
    return {"answer": _UNKNOWN, "citations": [], "supported": False}


class RagQAAgent(BaseAgentImplementation):
    def run(self, input_data: dict[str, Any], runner: AgentExecutionHelper) -> dict[str, Any]:
        res = runner.call_agent("search/semantic-search", {"query": input_data["question"], "documents": input_data["documents"], "top_k": 3})
        matches = [{**m, "content": _clean(m.get("content", ""))} for m in res.get("matches", []) if m.get("score", 0) > 0]
        matches = [m for m in matches if m["content"]]
        if not matches:
            return _unknown()
        if runner.provider.config.name == "mock":
            top = matches[0]
            return {"answer": top["content"], "citations": [{"source_id": top["id"], "title": top["title"], "quote": top["content"][:180]}], "supported": True}
        passages = [{"source_id": str(m["id"]), "title": m["title"], "content": m["content"]} for m in matches]
        out = runner.complete({"question": input_data["question"], "passages": passages})
        answer = str(out.get("answer") or "").strip()
        if out.get("supported") is not True or not answer:
            return _unknown()
        by_id = {p["source_id"]: p for p in passages}
        citations = []
        for c in out.get("citations") or []:
            p = by_id.get(str(c.get("source_id", "")).strip()) if isinstance(c, dict) else None
            if p is None or any(x["source_id"] == p["source_id"] for x in citations):
                continue
            quote = str(c.get("quote") or "").strip()
            # A quote must really be in the passage; otherwise cite the passage's opening.
            citations.append({"source_id": p["source_id"], "title": p["title"],
                              "quote": quote if quote and quote in p["content"] else p["content"][:180]})
        if not citations:
            p = passages[0]
            citations = [{"source_id": p["source_id"], "title": p["title"], "quote": p["content"][:180]}]
        return {"answer": answer, "citations": citations, "supported": True}
