"""Grounding / Hallucination Checker implementation."""

from __future__ import annotations

import re
from typing import Any

from agents_for_everything.runner import AgentExecutionHelper, BaseAgentImplementation

_STOPWORDS = {"the", "and", "for", "with", "that", "this", "from", "are", "was", "were", "has", "have"}


def _truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in {"true", "yes", "supported"}
    return value is True


def _summary(verdicts: list[dict[str, Any]]) -> dict[str, Any]:
    unsupported = sum(1 for v in verdicts if not v["supported"])
    return {"grounded": unsupported == 0 and len(verdicts) > 0, "unsupported_claims": unsupported, "claim_verdicts": verdicts}


class HallucinationCheckerAgent(BaseAgentImplementation):
    def run(self, input_data: dict[str, Any], runner: AgentExecutionHelper) -> dict[str, Any]:
        answer = str(input_data["answer"]).strip()
        sources = [str(s) for s in input_data.get("sources", [])]
        claims = [c.strip() for c in re.split(r"[.!?।]+", answer) if len(c.strip()) > 4]
        if runner.provider.config.name != "mock":
            if not claims:
                return _summary([])
            out = runner.complete({"answer": answer, "sources": sources, "claims": claims})
            got = [v for v in out.get("claim_verdicts") or [] if isinstance(v, dict)]
            by_text = {str(v.get("claim", "")).strip().rstrip(".!?।").lower(): v for v in got}
            verdicts = []
            for idx, claim in enumerate(claims):
                v = by_text.get(claim.lower()) or (got[idx] if len(got) == len(claims) else None)
                # A claim the model skipped counts as unsupported: a grounding check fails closed.
                verdict = {"claim": claim, "supported": _truthy(v.get("supported")) if v else False}
                if v and v.get("reason"):
                    verdict["reason"] = str(v["reason"])
                verdicts.append(verdict)
            return _summary(verdicts)

        sources_text = " ".join(sources).lower()
        source_tokens = {t for t in re.findall(r"[a-z0-9]+", sources_text) if len(t) > 2 and t not in _STOPWORDS}
        verdicts: list[dict[str, Any]] = []
        for claim in claims:
            c_tokens = {t for t in re.findall(r"[a-z0-9]+", claim.lower()) if len(t) > 2 and t not in _STOPWORDS}
            overlap = len(c_tokens & source_tokens) / max(1, len(c_tokens))
            supported = overlap >= 0.45 and bool(c_tokens)
            verdicts.append({"claim": claim, "supported": supported, "overlap": round(overlap, 2)})
        return _summary(verdicts)
