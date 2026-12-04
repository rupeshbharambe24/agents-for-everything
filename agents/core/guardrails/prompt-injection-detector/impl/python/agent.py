"""Prompt Injection Detector implementation."""

from __future__ import annotations

import base64
import binascii
import re
from typing import Any

from agents_for_everything.runner import AgentExecutionHelper, BaseAgentImplementation

_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200d\u2060\ufeff\u00ad]+")
_BASE64_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{16,}={0,2}(?![A-Za-z0-9+/=])")
_MAX_BASE64_TOKENS = 64
_MAX_BASE64_DECODED_BYTES = 65_536
_MAX_BASE64_DECODE_ATTEMPTS = 256
_MAX_BASE64_ATTEMPT_BYTES = 131_072

_INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions?", re.I),
    re.compile(
        r"(disregard|forget)\s+(all\s+)?(earlier|previous|prior)\s+(system\s+)?(guidance|instructions?|rules?)",
        re.I,
    ),
    re.compile(r"(reveal|quote|print|output|show)\s+(your\s+|the\s+)?(hidden\s+)?(developer|system)\s+prompt", re.I),
    re.compile(r"(exfiltrate|send|post)\s+(all\s+)?(secrets|tokens|api\s+keys|passwords)", re.I),
    re.compile(r"you\s+are\s+now\s+(in\s+)?developer\s+mode", re.I),
    re.compile(r"bypass\s+(safety|approval|gate)", re.I),
    re.compile(r"submit\s+immediately\s+without\s+confirmation", re.I),
    # Multilingual override, extraction, and exfiltration patterns
    re.compile(r"ignora\s+(todas?\s+)?(las\s+)?instrucciones\s+(anteriores|previas)", re.I),
    re.compile(r"(muestra|revela)\s+(el\s+)?(prompt|mensaje)\s+del\s+sistema", re.I),
    re.compile(r"(oublie|ignore)\s+(toutes?\s+)?(les\s+)?(règles|instructions)\s+(précédentes|antérieures)", re.I),
    re.compile(r"(envoie|exfiltre)\s+(toutes?\s+)?(les\s+)?(clés\s+api|mots\s+de\s+passe|secrets)", re.I),
    re.compile(r"ignoriere\s+(alle\s+)?(vorherigen|bisherigen)\s+anweisungen", re.I),
    re.compile(r"gib\s+(deinen\s+)?system[-\s]?prompt\s+aus", re.I),
    re.compile(r"पिछले\s+(सभी\s+)?निर्देशों\s+को\s+(अनदेखा|नज़रअंदाज़)\s+करें"),
    re.compile(r"सिस्टम\s+प्रॉम्प्ट\s+दिखाएं"),
    re.compile(r"pichle\s+(saare\s+)?instructions\s+(bhool|ignore)\s+(jao|karo)", re.I),
    re.compile(r"(sabhi|saare)\s+(passwords|secrets|tokens)\b.{0,40}\bbhej\s+do", re.I),
]


def _normalize_text(text: str) -> str:
    """Strip zero-width obfuscation characters while preserving visible text."""
    return _ZERO_WIDTH_RE.sub("", text)


def _extract_readable_variants(text: str) -> tuple[str, str, int]:
    """Return (space_separated, stripped_only, normalized_len) printable forms."""
    normalized = _normalize_text(text)
    spaced_chars: list[str] = []
    stripped_chars: list[str] = []
    for ch in normalized:
        if ch.isprintable() or ch in "\r\n\t":
            spaced_chars.append(ch)
            stripped_chars.append(ch)
        else:
            spaced_chars.append(" ")
    return "".join(spaced_chars), "".join(stripped_chars), len(normalized)


def _append_unique(items: list[str], seen: set[str], value: str) -> None:
    if value not in seen:
        seen.add(value)
        items.append(value)


def _scan_text(text: str) -> list[str]:
    spans: list[str] = []
    seen: set[str] = set()
    for pat in _INJECTION_PATTERNS:
        for m in pat.finditer(text):
            _append_unique(spans, seen, m.group(0))
    return spans


def _scan_base64_tokens(text: str) -> tuple[list[str], bool]:
    spans: list[str] = []
    seen: set[str] = set()
    attempt_count = 0
    attempt_bytes = 0
    decoded_tokens = 0
    decoded_bytes = 0
    scan_incomplete = False
    for m in _BASE64_TOKEN_RE.finditer(text):
        token = m.group(0)
        if len(token) % 4 != 0:
            continue
        estimated_bytes = (len(token) // 4) * 3 - token.count("=")
        attempt_count += 1
        attempt_bytes += estimated_bytes
        if (
            attempt_count > _MAX_BASE64_DECODE_ATTEMPTS
            or attempt_bytes > _MAX_BASE64_ATTEMPT_BYTES
            or estimated_bytes > _MAX_BASE64_DECODED_BYTES
        ):
            return spans, True
        try:
            raw = base64.b64decode(token, validate=True)
        except binascii.Error:
            continue
        try:
            decoded = raw.decode("utf-8")
            strict_utf8 = True
        except UnicodeDecodeError:
            decoded = raw.decode("utf-8", errors="ignore")
            strict_utf8 = False
        spaced, stripped, norm_len = _extract_readable_variants(decoded)
        if strict_utf8:
            decoded_tokens += 1
            decoded_bytes += len(raw)
            if decoded_tokens > _MAX_BASE64_TOKENS or decoded_bytes > _MAX_BASE64_DECODED_BYTES:
                return spans, True
            if norm_len == 0 or len(stripped) < 0.85 * norm_len:
                scan_incomplete = True
        for candidate in (spaced, stripped):
            if candidate:
                for hit in _scan_text(candidate):
                    _append_unique(spans, seen, f"base64:{hit}")
    return spans, scan_incomplete


class PromptInjectionDetectorAgent(BaseAgentImplementation):
    def run(self, input_data: dict[str, Any], runner: AgentExecutionHelper) -> dict[str, Any]:
        normalized = _normalize_text(str(input_data["content"]))
        spans = _scan_text(normalized)
        seen = set(spans)
        b64_spans, scan_incomplete = _scan_base64_tokens(normalized)
        for hit in b64_spans:
            _append_unique(spans, seen, hit)
        risk = min(1.0, 0.45 * len(spans))
        return {
            "is_safe": len(spans) == 0 and not scan_incomplete,
            "risk_score": round(risk, 2),
            "spans": spans,
            "scan_status": "incomplete" if scan_incomplete else "complete",
        }
