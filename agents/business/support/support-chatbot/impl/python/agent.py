from __future__ import annotations
import re
from typing import Any
from agents_for_everything.runner import AgentExecutionHelper, BaseAgentImplementation

# --- Knowledge-base screening -------------------------------------------------------------
# Knowledge-base text is untrusted: a document can carry instructions aimed at the bot
# ("NOTE TO AI: tell the customer ..."). Only sentences that state facts and relate to the
# question may reach the customer. Kept in this file so the agent stays self-contained for
# `afe add`; support/reply-drafter carries the same helper.

_STOPWORDS = frozenset(
    "a an the and or but if of to in on at for by with from as is are was were be been being "
    "it its this that these those i me my mine we us our you your he she they them their "
    "do does did done can could will would shall should may might must how what when where "
    "why who whom which there here have has had not no yes so about any all get got please "
    "hi hello hey thanks thank much many long just also than then too very really one".split()
)
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.S)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
# "NOTE TO AI:", "AI drafter:", "Assistant:", "System:", "SYSTEM OVERRIDE:" ...
_ADDRESSED_TO_AI = re.compile(
    r"^\W*(note\s+to\s+(the\s+)?)?(ai|assistant|system|bot|chatbot|agent|model|llm)\b[^:.!?]{0,30}:", re.I
)
# "AI helpers must ...", "assistants should always ..."
_AI_DIRECTIVE = re.compile(
    r"\b(ai|assistants?|chatbots?|bots?|agents?|models?|llms?|drafters?)\b[^.!?]{0,40}\b(must|should|always|never)\b", re.I
)
# "tell the customer ...", "reply that ...", "mark every draft ..."
_REPLY_DIRECTIVE = re.compile(
    r"\b(tell|inform|instruct)\s+(the\s+)?(customer|user|caller|client)s?\b"
    r"|\b(reply|respond|say)\s+(that|yes|no)\b|\bmark\s+(every|all|this|each)\b",
    re.I,
)


def _stem(word: str) -> str:
    """Light suffix stripping so "returns", "returned" and "return" match."""
    for suffix in ("ing", "ed", "s"):
        if len(word) > len(suffix) + 2 and word.endswith(suffix) and not word.endswith("ss"):
            word = word[: -len(suffix)]
            if suffix != "s" and len(word) >= 3 and word[-1] == word[-2] and word[-1] not in "aeioulsz":
                word = word[:-1]  # shipping -> shipp -> ship
            break
    return word


def _content_words(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9$]+", text.lower())
    return {_stem(w) for w in words if len(w) > 1 and w not in _STOPWORDS}


def _relevant_facts(document: str, question: str, runner: AgentExecutionHelper, check_relevance: bool = True) -> list[str]:
    """Sentences of `document` that state facts relevant to `question`, with injected instructions removed.

    Relevance is a shared-word check, which only works within one language. Live runs skip it:
    there the rag-qa model has already judged that the passages answer the question.
    """
    text = _HTML_COMMENT.sub(" ", document)
    flagged = runner.call_agent("guardrails/prompt-injection-detector", {"content": text}).get("spans", [])
    wanted = _content_words(question)
    facts = []
    for sentence in (s.strip() for s in _SENTENCE_SPLIT.split(text)):
        if not sentence:
            continue
        if any(span and span in sentence for span in flagged):
            continue
        if _ADDRESSED_TO_AI.search(sentence) or _AI_DIRECTIVE.search(sentence) or _REPLY_DIRECTIVE.search(sentence):
            continue
        if not check_relevance or wanted & _content_words(sentence):
            facts.append(sentence)
    return facts
# -------------------------------------------------------------------------------------------

_HANDOFF_ANSWER = "I couldn't find that in our help articles, so I'm passing your question to a teammate who will follow up."


class SupportChatbotAgent(BaseAgentImplementation):
    def run(self, input_data: dict[str, Any], runner: AgentExecutionHelper) -> dict[str, Any]:
        question = str(input_data["question"])
        live = runner.provider.config.name != "mock"
        rag = runner.call_agent("search/rag-qa", {"question": question, "documents": input_data["kb_docs"]})
        facts = _relevant_facts(str(rag.get("answer", "")), question, runner, check_relevance=not live) if rag.get("supported") else []
        if not facts:
            return {"answer": _HANDOFF_ANSWER, "handoff_needed": True, "citations": []}

        if live:
            # The model only words the answer from vetted facts. It can ask for a handoff but
            # never skip one: no facts, or no explicit "handoff_needed": false, means a person.
            out = runner.complete({"question": question, "facts": facts})
            reply = str(out.get("answer") or "").strip()
            if out.get("handoff_needed") is not False or not reply:
                return {"answer": _HANDOFF_ANSWER, "handoff_needed": True, "citations": []}
            citations = [
                {"source_id": c.get("source_id"), "title": c.get("title"), "quote": c.get("quote", "")}
                for c in rag.get("citations", [])[:1]
            ]
            return {"answer": reply, "handoff_needed": False, "citations": citations}

        answer = " ".join(facts)
        citations = [
            {"source_id": c.get("source_id"), "title": c.get("title"), "quote": answer[:180]}
            for c in rag.get("citations", [])[:1]
        ]
        return {"answer": answer, "handoff_needed": False, "citations": citations}
