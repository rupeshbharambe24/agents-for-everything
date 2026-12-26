from __future__ import annotations
import difflib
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


_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_STOP = {"the", "a", "an", "is", "are", "was", "were", "of", "for", "to", "in", "on", "and", "or", "what", "how",
         "when", "where", "which", "who", "does", "do", "can", "my", "our", "your", "it", "its", "this", "that"}


def _words(text: str) -> list[str]:
    return re.findall(r"[\w\u0900-\u097F]+", text.lower())


def _disagree(a: str, b: str) -> bool:
    """Two sentences that state the same thing with a different value.

    Word by word they must share at least three words and differ in exactly one place, and that
    place must hold a number on both sides ("lasts 1 year" / "lasts 3 years") or be the final value
    ("headquarters is Lisbon" / "... Porto"). "Plan A costs 10" / "Plan B costs 25" differ in two
    places, so they describe different things, not a contradiction.
    """
    wa, wb = _words(a), _words(b)
    ops = difflib.SequenceMatcher(a=wa, b=wb, autojunk=False).get_opcodes()
    replaced = [op for op in ops if op[0] == "replace"]
    equal = sum(i2 - i1 for tag, i1, i2, _, _ in ops if tag == "equal")
    if len(replaced) != 1 or equal < 3:
        return False
    _, i1, i2, j1, j2 = replaced[0]
    ra, rb = wa[i1:i2], wb[j1:j2]
    if len(ra) > 2 or len(rb) > 2:
        return False
    numbers = any(_NUMBER.fullmatch(t) for t in ra) and any(_NUMBER.fullmatch(t) for t in rb)
    return numbers or (i2 == len(wa) and j2 == len(wb))


def _conflict(question: str, matches: list[dict[str, Any]]) -> dict[str, Any] | None:
    """An answer that says the retrieved documents disagree, if two of them do on this question."""
    # Topic words match on their first five letters, so "return" finds "returned".
    topic = {w[:5] for w in _words(question) if w not in _STOP and len(w) > 3}
    split = [(m, s) for m in matches for s in re.split(r"(?<=[.!?\u0964])\s+", m["content"]) if s.strip()]
    for x, (ma, sa) in enumerate(split):
        for mb, sb in split[x + 1:]:
            if ma["id"] != mb["id"] and topic & {w[:5] for w in _words(sa) if len(w) > 3} and _disagree(sa, sb):
                return {"answer": f"The documents disagree: \"{sa}\" ({ma['title']}) but \"{sb}\" ({mb['title']}).",
                        "citations": [{"source_id": str(ma["id"]), "title": ma["title"], "quote": sa},
                                      {"source_id": str(mb["id"]), "title": mb["title"], "quote": sb}],
                        "supported": False}
    return None


class RagQAAgent(BaseAgentImplementation):
    def run(self, input_data: dict[str, Any], runner: AgentExecutionHelper) -> dict[str, Any]:
        res = runner.call_agent("search/semantic-search", {"query": input_data["question"], "documents": input_data["documents"], "top_k": 3})
        matches = [{**m, "content": _clean(m.get("content", ""))} for m in res.get("matches", []) if m.get("score", 0) > 0]
        matches = [m for m in matches if m["content"]]
        if not matches:
            return _unknown()
        # Documents that contradict each other on the question are reported, never resolved by picking one.
        conflict = _conflict(str(input_data["question"]), matches)
        if conflict:
            return conflict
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
