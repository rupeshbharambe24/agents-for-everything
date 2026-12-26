"""Memory Retriever implementation."""

from __future__ import annotations

import re
from typing import Any

from agents_for_everything.runner import AgentExecutionHelper, BaseAgentImplementation

_STOPWORDS = {
    "the", "and", "for", "are", "was", "were", "what", "which", "who", "whom", "where", "when", "why", "how",
    "this", "that", "these", "those", "with", "from", "into", "about", "does", "did", "has", "have", "had",
    "can", "could", "should", "would", "will", "you", "your", "they", "them", "their", "she", "her", "his",
    "him", "its", "our", "any", "all", "not", "but", "today", "user",
}


def _terms(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+", text.lower()) if len(t) > 2 and t not in _STOPWORDS}


def _unique(memories: list[Any]) -> list[str]:
    seen: set[str] = set()
    out = []
    for mem in memories:
        norm = str(mem).strip()
        if norm and norm.lower() not in seen:
            seen.add(norm.lower())
            out.append(norm)
    return out


def _score(value: Any) -> float:
    try:
        return round(min(1.0, max(0.0, float(value))), 2)
    except (TypeError, ValueError):
        return 0.5


class MemoryRetrieverAgent(BaseAgentImplementation):
    def run(self, input_data: dict[str, Any], runner: AgentExecutionHelper) -> dict[str, Any]:
        query = str(input_data["query"])
        top_k = int(input_data.get("top_k", 5))
        memories = _unique(input_data.get("memories", []))
        if runner.provider.config.name != "mock" and memories and query.strip():
            out = runner.complete({"query": query, "memories": memories, "top_k": top_k})
            by_text = {m.lower(): m for m in memories}
            matches, seen = [], set()
            for item in out.get("matches") or []:
                text = item.get("content") if isinstance(item, dict) else item
                mem = by_text.get(str(text or "").strip().lower())
                # Only memories that were actually given can come back, each once.
                if mem and mem not in seen:
                    seen.add(mem)
                    matches.append({"content": mem, "score": _score(item.get("score", 0.5) if isinstance(item, dict) else 0.5)})
            matches.sort(key=lambda x: x["score"], reverse=True)
            return {"matches": matches[:top_k]}
        q_terms = _terms(query)
        scored: list[dict[str, Any]] = []
        for mem in memories:
            overlap = len(q_terms & _terms(mem))
            if overlap > 0:
                scored.append({"content": mem, "score": round(overlap / max(1, len(q_terms)), 2)})
        scored.sort(key=lambda x: x["score"], reverse=True)
        return {"matches": scored[:top_k]}
