"""Reversible PII Redactor supporting global and Indian PII patterns."""

from __future__ import annotations

import re
from typing import Any

from agents_for_everything.runner import AgentExecutionHelper, BaseAgentImplementation

_DIGIT_WORD = r"(?:zero|oh|one|two|three|four|five|six|seven|eight|nine)"

# Order matters: earlier patterns claim their text first (a card number must not be read as
# an Aadhaar number, an e-mail address must not be read as a UPI ID). When a pattern has a
# group named `v`, only that group is masked ("DOB 12/04/1990" keeps "DOB").
_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("email", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("email", re.compile(r"\b[\w.+-]+\s*[\[(]\s*at\s*[\])]\s*[\w-]+(?:\s*[\[(]\s*dot\s*[\])]\s*[A-Za-z]{2,})+", re.I)),
    ("upi", re.compile(r"\b[\w.-]{2,}@[A-Za-z][A-Za-z0-9]+\b(?![\w@]|\.\w)")),
    ("card", re.compile(r"\b\d(?:[ -]?\d){12,18}\b")),
    # Before Aadhaar: "+919876543210" and "+91 98765 43210" are phone numbers.
    ("phone", re.compile(r"(?<![\w+])\+91[-\s]?[6-9]\d{4}[-\s]?\d{5}\b")),
    ("pan", re.compile(r"\b[A-Za-z]{5}[0-9]{4}[A-Za-z]\b")),
    ("aadhaar", re.compile(r"\b[2-9]\d{3}[\s.-]?\d{4}[\s.-]?\d{4}\b")),
    ("ssn", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("phone", re.compile(r"\b(?:\+?91[-\s]?)?[6-9]\d{9}\b|\b\+?1[-.\s]?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}\b")),
    ("phone", re.compile(r"(?<![\w(])\(\d{3}\)\s?\d{3}[-.\s]\d{4}\b")),
    ("phone", re.compile(rf"\b{_DIGIT_WORD}(?:[\s-]+{_DIGIT_WORD}){{9,11}}\b", re.I)),
    ("passport", re.compile(r"\bpassport\s*(?:no\.?|number|#)?\s*:?\s*(?P<v>[A-Z][0-9]{7})\b", re.I)),
    ("dob", re.compile(r"\b(?:dob|d\.o\.b\.?|date of birth|born on)\s*:?\s*(?P<v>\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4})", re.I)),
]


def _luhn_ok(number: str) -> bool:
    digits = [int(c) for c in number if c.isdigit()]
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
    return total % 10 == 0


class _Redactor:
    def __init__(self) -> None:
        self.rmap: dict[str, str] = {}
        self.found: list[str] = []
        self.counter = 0

    def token(self, label: str, value: str) -> str:
        self.counter += 1
        tok = f"[{label.upper()}_{self.counter}]"
        self.rmap[tok] = value
        if label not in self.found:
            self.found.append(label)
        return tok

    def apply_rules(self, text: str) -> str:
        for label, pat in _PATTERNS:
            def _repl(m: re.Match[str], lbl: str = label) -> str:
                if lbl == "card" and not _luhn_ok(m.group(0)):
                    return m.group(0)
                if "v" in m.groupdict():
                    whole, start = m.group(0), m.start()
                    return whole[: m.start("v") - start] + self.token(lbl, m.group("v")) + whole[m.end("v") - start :]
                return self.token(lbl, m.group(0))
            text = pat.sub(_repl, text)
        return text

    def apply_spans(self, text: str, spans: list[tuple[str, str]]) -> str:
        # Longest first, so "Meenakshi Raghavan" is masked before a bare "Meenakshi".
        for label, value in sorted(spans, key=lambda s: -len(s[1])):
            if value and value in text:
                text = text.replace(value, self.token(label, value))
        return text


def _model_spans(out: dict[str, Any], text: str) -> list[tuple[str, str]]:
    """PII the model found, as (label, exact text) pairs that really occur in `text`."""
    spans = []
    rmap = out.get("redaction_map")
    for tok, value in (rmap.items() if isinstance(rmap, dict) else []):
        value = str(value).strip()
        m = re.match(r"\[?([A-Za-z_]+?)_?\d*\]?$", str(tok).strip())
        label = (m.group(1) if m else "pii").strip("_").lower() or "pii"
        # Never "redact" our own tokens or text the model made up.
        if len(value) >= 2 and value in text and not re.fullmatch(r"\[[A-Z_]+_\d+\]", value):
            spans.append((label, value))
    return spans


class PIIRedactorAgent(BaseAgentImplementation):
    def run(self, input_data: dict[str, Any], runner: AgentExecutionHelper) -> dict[str, Any]:
        text = str(input_data["text"])
        red = _Redactor()
        redacted = red.apply_rules(text)
        if runner.provider.config.name != "mock" and redacted.strip():
            # The model only sees text the rules have already masked, and can only add spans.
            out = runner.complete({"text": redacted})
            redacted = red.apply_spans(redacted, _model_spans(out, redacted))
        return {"redacted_text": redacted, "redaction_map": red.rmap, "pii_found": red.found}
