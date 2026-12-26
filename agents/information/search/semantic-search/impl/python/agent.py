from __future__ import annotations
from typing import Any
from agents_for_everything.runner import AgentExecutionHelper, BaseAgentImplementation


def _score(value: Any) -> float:
    try:
        return round(min(1.0, max(0.0, float(value))), 2)
    except (TypeError, ValueError):
        return 0.0


class SemanticSearchAgent(BaseAgentImplementation):
    def run(self, input_data: dict[str, Any], runner: AgentExecutionHelper) -> dict[str, Any]:
        docs = input_data.get("documents", [])
        if runner.provider.config.name == "mock" or not docs or not str(input_data.get("query", "")).strip():
            return runner.call_tool("afe/vector-store", input_data)
        # Live: the store supplies every candidate with its provenance id; the model judges
        # relevance by meaning (paraphrases, other languages, keyword stuffing).
        top_k = int(input_data.get("top_k", 5))
        cands = runner.call_tool("afe/vector-store", {**input_data, "top_k": len(docs)}).get("matches", [])
        out = runner.complete({
            "query": input_data["query"],
            "documents": [{"id": c["id"], "title": c["title"], "content": c["content"]} for c in cands],
            "top_k": top_k,
        })
        by_id = {str(c["id"]): c for c in cands}
        by_title = {str(c["title"]).strip().lower(): c for c in cands}
        scores: dict[str, float] = {}
        for m in out.get("matches") or []:
            if not isinstance(m, dict):
                continue
            cand = by_id.get(str(m.get("id", "")).strip()) or by_title.get(str(m.get("title", "")).strip().lower())
            if cand is not None:
                scores[cand["id"]] = max(scores.get(cand["id"], 0.0), _score(m.get("score")))
        ranked = sorted(cands, key=lambda c: (-scores.get(c["id"], 0.0), -c["score"]))
        # Documents the model found irrelevant are dropped, so callers can say "not found".
        return {"matches": [{**c, "score": scores[c["id"]]} for c in ranked if scores.get(c["id"], 0.0) > 0][:top_k]}
