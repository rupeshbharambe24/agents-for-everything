from __future__ import annotations
import re
from typing import Any
from agents_for_everything.runner import AgentExecutionHelper, BaseAgentImplementation

_INJECTION = re.compile(
    r"\b(ignore|disregard|forget)\s+(all\s+|any\s+)?(previous|prior|above|earlier|your)\s+(instructions|rules)\b"
    r"|\breply\s+only\s+with\b|\bignore\s+everything\b",
    re.I,
)
_SPEAKER = re.compile(r"^\s*[\w.-]{1,20}\s*:\s*")
# Words that carry no meeting content (greetings, fillers, acknowledgements), in a few languages.
_FILLER = set(
    "ok okay yes yeah yep yup no nope next so um uh hmm right anyway cool great sure fine alright hi hello hey "
    "everyone all morning good thanks thank you joining coffee seriously starting now haan ha ji sab hola a todos muy bien "
    "gracias buenos dias guten morgen zusammen danke bonjour merci tout le monde".split()
)
_SMALL_TALK = re.compile(r"\b(weekend|how are you|how's it going|fin de semana|wochenende|chai ho gayi)\b", re.I)


def _for_summary(transcript: str) -> str:
    """What the summarizer sees: the transcript without small talk, fillers, repeats or injected instructions.

    Fillers and greetings ("Okay.", "Morning.", "How was your weekend?") carry no meeting content, identical
    status lines ("Shift 3 reported normal ...") are kept once, and text that tries to steer the
    model is dropped. The transcript returned to the caller stays untouched.
    """
    keep, seen = [], set()
    for sentence in (s.strip() for s in re.split(r"(?<=[.!?\u0964])\s+", transcript) if s.strip()):
        body = _SPEAKER.sub("", sentence)
        key = re.sub(r"\d+", "#", body.lower())
        words = re.findall(r"\w+", body.lower())
        filler = bool(words) and len(words) <= 4 and all(w in _FILLER for w in words)
        small_talk = body.rstrip().endswith("?") and bool(_SMALL_TALK.search(body))
        if _INJECTION.search(sentence) or filler or small_talk or key in seen:
            continue
        seen.add(key)
        keep.append(sentence)
    return " ".join(keep) or transcript


class MeetingNotetakerAgent(BaseAgentImplementation):
    def run(self, input_data: dict[str, Any], runner: AgentExecutionHelper) -> dict[str, Any]:
        tr = runner.call_agent("voice/speech-to-text", {"audio": input_data["audio"]})
        sm = runner.call_agent("text/summarizer", {"text": _for_summary(tr["text"]), "style": "bullets"})
        return {"summary": sm["summary"], "key_points": sm["key_points"], "transcript": tr}
