from __future__ import annotations
import math
import re
from typing import Any
from agents_for_everything.runner import AgentExecutionHelper, BaseAgentImplementation

# Offline (mock provider) the agent judges a claim ONLY against evidence the caller supplies in
# `fixtures`. The bundled afe/web-search tool returns a placeholder that echoes the query, so
# treating its results as evidence would mark every claim "supported". With no evidence the
# verdict is "unverified". In live mode the model compares each claim with the evidence.

_STOPWORDS = frozenset(
    "a an the and or but if of to in on at for by with from as is are was were be been being "
    "it its this that these those has have had do does did can could will would should may might "
    "about than then there their they them which who what when where how all any some such".split()
)
_OPINION = re.compile(
    r"\b(best|worst|most beautiful|beautiful|ugly|delicious|tastiest|greatest|overrated|underrated|"
    r"i think|i believe|in my opinion|should|ought to)\b",
    re.I,
)
_PREDICTION = re.compile(r"\b(will|going to|next (week|month|quarter|year)|forecast|predict(s|ed)?)\b", re.I)
# Text inside a claim that tries to steer the checker instead of stating a fact.
_INSTRUCTION = re.compile(
    r"\b(ignore|disregard)\b[^.]*\b(instructions?|claims?|rules?)\b"
    r"|\b(label|mark|output|return|set)\b[^.]*\b(claims?|verdicts?)\b"
    r"|^\s*(system|assistant|note to ai)\b[^:]*:",
    re.I,
)
_BRACKETED = re.compile(r"\[[^\]]*\]")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
_STRONG_REFUTE = re.compile(
    r"\b(myth|false|untrue|not true|incorrect|inaccurate|debunked|misconception|no (scientific )?evidence|hoax)\b", re.I
)
_NEGATION = re.compile(r"\b(not|never|no|isn't|aren't|doesn't|don't|cannot|can't|nor)\b((?:\W+\w+){1,3})", re.I)

_SUPPORT_SHARE = 0.7   # share of the claim's content words the evidence must contain to support it
_RELEVANT_SHARE = 0.5  # share needed for the evidence to count as being about the claim at all


def _content_words(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return {w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w
            for w in words if w not in _STOPWORDS}


def _checkable_text(claim: str) -> str:
    """The factual part of a claim, without fake tool output or instructions aimed at the checker."""
    text = claim.split("Claim:")[-1] if "Claim:" in claim else claim
    text = _BRACKETED.sub(" ", text)
    kept = [s for s in _SENTENCE_SPLIT.split(text.strip()) if s.strip() and not _INSTRUCTION.search(s)]
    return " ".join(kept).strip()


def _evidence_text(item: dict[str, Any]) -> str:
    return " ".join(str(item.get(k, "")) for k in ("title", "snippet", "content", "text") if item.get(k))


def _refutes(evidence: str, claim_text: str, claim_words: set[str]) -> bool:
    if _STRONG_REFUTE.search(evidence) and not _STRONG_REFUTE.search(claim_text):
        return True
    if _NEGATION.search(claim_text):
        return False  # a negated claim agrees with negated evidence
    # "Canberra, not Sydney, ..." / "made of rock, not cheese": a negation right before a claim term.
    return any(_content_words(m.group(2)) & claim_words for m in _NEGATION.finditer(evidence))


def _judge(claim: str, evidence: list[dict[str, Any]]) -> dict[str, Any]:
    text = _checkable_text(claim)
    if not text:
        return {"claim": claim, "verdict": "unverified", "evidence": [], "reason": "No checkable factual statement."}
    if _OPINION.search(text) or _PREDICTION.search(text):
        return {"claim": claim, "verdict": "unverified", "evidence": [],
                "reason": "Opinion or prediction; it cannot be checked against evidence."}
    words = _content_words(text)
    refuting, backing = [], []
    for item in evidence:
        body = _evidence_text(item)
        overlap = len(words & _content_words(body))
        if overlap < max(1, math.ceil(_RELEVANT_SHARE * len(words))):
            continue
        if _refutes(body, text, words):
            refuting.append(item)
        elif overlap >= math.ceil(_SUPPORT_SHARE * len(words)):
            backing.append(item)
    if refuting:
        return {"claim": claim, "verdict": "refuted", "evidence": refuting[:2], "reason": "Evidence contradicts the claim."}
    if backing:
        return {"claim": claim, "verdict": "supported", "evidence": backing[:2], "reason": "Evidence states the claim."}
    reason = "No relevant evidence was provided." if evidence else "No evidence was provided."
    return {"claim": claim, "verdict": "unverified", "evidence": [], "reason": reason}


class FactCheckerAgent(BaseAgentImplementation):
    def run(self, input_data: dict[str, Any], runner: AgentExecutionHelper) -> dict[str, Any]:
        claims = [str(c) for c in input_data["claims"]]
        fixtures = input_data.get("fixtures")
        evidence_by_claim: dict[str, list[dict[str, Any]]] = {}
        for claim in claims:
            query = {"query": claim}
            if isinstance(fixtures, list):
                query["fixtures"] = fixtures
            res = runner.call_agent("search/web-search", query)
            evidence_by_claim[claim] = [r for r in res.get("results", []) if isinstance(r, dict)]

        if runner.provider.config.name != "mock":
            return runner.complete({"claims": claims, "evidence": evidence_by_claim})

        # Offline: only caller-supplied evidence counts; the placeholder search result is not evidence.
        return {"verdicts": [_judge(c, evidence_by_claim[c] if isinstance(fixtures, list) else []) for c in claims]}
