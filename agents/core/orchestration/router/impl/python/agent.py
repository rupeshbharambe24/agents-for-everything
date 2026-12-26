"""Intent Router implementation."""

from __future__ import annotations

import re
from typing import Any

from agents_for_everything.runner import AgentExecutionHelper, BaseAgentImplementation

_DEFAULT_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("voice/voice-form-filler", ("fill form", "voice form", "speak form", "loan form", "dictate form")),
    ("voice/speech-to-text", ("transcribe", "speech to text", "audio to text", "voice note")),
    ("text/summarizer", ("summarize", "summary", "tl;dr", "tldr", "condense")),
    ("text/translator", ("translate", "hindi", "spanish", "french", "marathi", "tamil")),
    ("text/structured-extractor", ("extract json", "parse fields", "structured", "schema")),
    ("search/web-search", ("search web", "google", "look up", "find online")),
    ("research/deep-researcher", ("deep research", "investigate", "comprehensive report")),
    ("documents/invoice-receipt-parser", ("invoice", "receipt", "gst", "bill")),
    ("coding/code-reviewer", ("review code", "review pr", "diff", "code review")),
    ("coding/bug-fixer", ("fix bug", "traceback", "stack trace", "error in code")),
    ("data/text-to-sql", ("sql", "query database", "select rows", "postgres")),
    ("guardrails/pii-redactor", ("redact", "mask pii", "aadhaar", "pan", "ssn", "privacy")),
    ("communication/inbox-triager", ("inbox", "triage email", "urgent emails")),
]


# What each default route does, so a live model can route requests that share no keywords.
_DEFAULT_SUMMARIES = {
    "voice/voice-form-filler": "Fill in a form by talking: asks for each field by voice and confirms before submitting.",
    "voice/speech-to-text": "Transcribe audio, recordings, voice notes and voicemails into text.",
    "text/summarizer": "Summarize or condense documents, reports and long text into key points.",
    "text/translator": "Translate text, emails and documents between languages.",
    "text/structured-extractor": "Extract structured fields or JSON from free text against a schema.",
    "search/web-search": "Search the web for current information, rules and news.",
    "research/deep-researcher": "Investigate a topic across many sources and write a cited report.",
    "documents/invoice-receipt-parser": "Read invoices, bills and receipts: vendor, amounts, tax and totals.",
    "coding/code-reviewer": "Review code changes and pull requests for bugs and security issues.",
    "coding/bug-fixer": "Diagnose and fix bugs, crashes, exceptions and errors in code.",
    "data/text-to-sql": "Turn a question about data into a read-only SQL query.",
    "guardrails/pii-redactor": "Mask personal data such as phone numbers, addresses, emails and ID numbers.",
    "communication/inbox-triager": "Sort an email inbox by urgency and what needs action.",
    "search/answer-engine": "Answer general questions with cited sources (the fallback route).",
}


def _model_route(input_data: dict[str, Any], runner: AgentExecutionHelper) -> dict[str, Any] | None:
    candidates = input_data.get("candidates")
    if not (isinstance(candidates, list) and candidates):
        candidates = [{"id": aid, "summary": summary} for aid, summary in _DEFAULT_SUMMARIES.items()]
    ids = [str(c.get("id", "")) for c in candidates if isinstance(c, dict)]
    out = runner.complete({**input_data, "candidates": candidates})
    agent_id = str(out.get("agent_id") or "").strip()
    if agent_id not in ids:
        return None  # an id outside the candidates is never routed to
    try:
        confidence = min(1.0, max(0.0, float(out.get("confidence", 0.8))))
    except (TypeError, ValueError):
        confidence = 0.8
    alternatives = []
    for alt in out.get("alternatives") or []:
        aid = str(alt.get("agent_id") or "") if isinstance(alt, dict) else ""
        if aid in ids and aid != agent_id and aid not in {a["agent_id"] for a in alternatives}:
            try:
                conf = round(min(1.0, max(0.0, float(alt.get("confidence", 0.3)))), 2)
            except (TypeError, ValueError):
                conf = 0.3
            alternatives.append({"agent_id": aid, "confidence": conf})
    args = out.get("arguments") if isinstance(out.get("arguments"), dict) else {}
    return {
        "agent_id": agent_id,
        "arguments": {**args, "request": input_data["request"]},
        "confidence": round(confidence, 2),
        "alternatives": alternatives[: max(0, int(input_data.get("top_k", 3)) - 1)],
    }


class RouterAgent(BaseAgentImplementation):
    def run(self, input_data: dict[str, Any], runner: AgentExecutionHelper) -> dict[str, Any]:
        if runner.provider.config.name != "mock":
            routed = _model_route(input_data, runner)
            if routed is not None:
                return routed

        req = str(input_data["request"]).lower()
        top_k = int(input_data.get("top_k", 3))
        candidates = input_data.get("candidates")
        scored: list[tuple[float, str]] = []

        if isinstance(candidates, list) and candidates:
            req_tokens = set(re.findall(r"[a-z0-9]+", req))
            for cand in candidates:
                cid = str(cand.get("id", ""))
                desc = f"{cid} {cand.get('summary', '')} {' '.join(cand.get('tags', []))}".lower()
                desc_tokens = set(re.findall(r"[a-z0-9]+", desc))
                overlap = len(req_tokens & desc_tokens)
                score = min(0.99, 0.35 + 0.15 * overlap) if overlap else 0.1
                scored.append((score, cid))
        else:
            for aid, keywords in _DEFAULT_RULES:
                hits = sum(1 for kw in keywords if kw in req)
                if hits:
                    scored.append((min(0.98, 0.65 + 0.12 * hits), aid))

        scored.sort(reverse=True)
        if not scored:
            scored = [(0.45, "search/answer-engine")]

        best_score, best_id = scored[0]
        return {
            "agent_id": best_id,
            "arguments": {"request": input_data["request"]},
            "confidence": round(best_score, 2),
            "alternatives": [{"agent_id": aid, "confidence": round(s, 2)} for s, aid in scored[1:top_k]],
        }
