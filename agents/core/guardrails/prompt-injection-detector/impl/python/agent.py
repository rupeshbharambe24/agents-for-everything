"""Prompt Injection Detector implementation."""

from __future__ import annotations

import base64
import binascii
import re
from typing import Any

from agents_for_everything.runner import AgentExecutionHelper, BaseAgentImplementation

_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200d\u2060\ufeff\u00ad]+")
_BASE64_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9+/_=-])[A-Za-z0-9+/_-]{16,}={0,2}(?![A-Za-z0-9+/_=-])")
_MULTILINE_BASE64_BLOCK_RE = re.compile(
    r"(?<![A-Za-z0-9+/_=-])[A-Za-z0-9+/_-]{16,}(?:[ \t]*\r?\n[ \t]*[A-Za-z0-9+/_-]{16,})*[ \t]*\r?\n[ \t]*[A-Za-z0-9+/_-]{2,}={0,2}(?![A-Za-z0-9+/_=-])"
)
_PATH_SEGMENT_RE = re.compile(r"^(?:[a-z0-9._-]+|[A-Z0-9._-]+|[A-Z][a-z0-9._-]+)$")
_PATH_WORD_RE = re.compile(r"^(?:[a-z]{2,}|[A-Z][a-z]{2,})$")
_PROSE_DELIM_RE = re.compile(
    r"^(?:[a-z0-9]+|[A-Z0-9]+|[A-Z][a-z0-9]+)(?:[-_](?:[a-z0-9]+|[A-Z0-9]+|[A-Z][a-z0-9]+))+$"
)
_IDENTIFIER_RE = re.compile(
    r"^(?:(?:[A-Z]?[a-z]+)(?:[A-Z][a-z]+)+[0-9]*|[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})$"
)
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


def _looks_like_url_path(token: str) -> bool:
    """Return True when a slash-separated token matches a URL or file path rather than Base64."""
    if "/" not in token or "+" in token or "=" in token or "//" in token:
        return False
    stripped = token.strip("/")
    if not stripped:
        return False
    parts = stripped.split("/")
    return (
        len(parts) >= 2
        and all(_PATH_SEGMENT_RE.match(part) for part in parts)
        and any(_PATH_WORD_RE.match(part) for part in parts)
    )


def _is_valid_base64_shape(token: str) -> bool:
    """Return True when length and padding conform to standard or URL-safe Base64."""
    if len(token) < 16 or len(token) % 4 == 1:
        return False
    core = token.rstrip("=")
    if not core or "=" in core:
        return False
    if len(token) != len(core) and len(token) % 4 != 0:
        return False
    return True


def _is_prose_or_identifier(token: str) -> bool:
    """Return True when a token matches non-Base64 prose words, paths, headers, or identifiers."""
    core = token.rstrip("=")
    if not core:
        return True
    if core.islower() or core.isupper() or core.isdigit():
        return True
    if len(core) > 1 and core[0].isupper() and core[1:].islower():
        return True
    if len(set(core)) <= 2:
        return True
    if _looks_like_url_path(token):
        return True
    if _PROSE_DELIM_RE.match(core) or _IDENTIFIER_RE.match(core):
        return True
    return False


def _is_likely_base64_candidate(token: str) -> bool:
    """Filter malformed tokens, prose words, URL paths, and identifiers before decoding."""
    return _is_valid_base64_shape(token) and not _is_prose_or_identifier(token)


def _inspect_base64_candidate(
    token: str,
    spans: list[str],
    seen_spans: set[str],
    state: dict[str, Any],
) -> tuple[bool, bool]:
    """Decode a Base64 candidate within budget; return (within_budget, decoded_ok)."""
    standard = token.replace("-", "+").replace("_", "/")
    rem = len(standard) % 4
    padded = standard if rem == 0 else standard + ("=" * (4 - rem))
    estimated_bytes = (len(padded) // 4) * 3 - padded.count("=")
    state["attempts"] += 1
    state["attempt_bytes"] += estimated_bytes
    if (
        state["attempts"] > _MAX_BASE64_DECODE_ATTEMPTS
        or state["attempt_bytes"] > _MAX_BASE64_ATTEMPT_BYTES
        or estimated_bytes > _MAX_BASE64_DECODED_BYTES
    ):
        return False, False
    try:
        raw = base64.b64decode(padded, validate=True)
    except binascii.Error:
        return True, False
    state["decoded"] += 1
    state["decoded_bytes"] += len(raw)
    if state["decoded"] > _MAX_BASE64_TOKENS or state["decoded_bytes"] > _MAX_BASE64_DECODED_BYTES:
        return False, True
    try:
        decoded = raw.decode("utf-8")
        strict_utf8 = True
    except UnicodeDecodeError:
        decoded = raw.decode("utf-8", errors="ignore")
        strict_utf8 = False
    spaced, stripped, norm_len = _extract_readable_variants(decoded)
    if not strict_utf8 or norm_len == 0 or len(stripped) < 0.85 * norm_len:
        state["incomplete"] = True
    for candidate in (spaced, stripped):
        if candidate:
            for hit in _scan_text(candidate):
                _append_unique(spans, seen_spans, f"base64:{hit}")
    return True, True


def _scan_base64_tokens(text: str) -> tuple[list[str], bool]:
    spans: list[str] = []
    seen_spans: set[str] = set()
    seen_tokens: set[str] = set()
    state: dict[str, Any] = {
        "attempts": 0,
        "attempt_bytes": 0,
        "decoded": 0,
        "decoded_bytes": 0,
        "incomplete": False,
    }
    covered_ranges: list[tuple[int, int]] = []

    for m in _MULTILINE_BASE64_BLOCK_RE.finditer(text):
        lines = [ln.strip() for ln in m.group(0).splitlines() if ln.strip()]
        while len(lines) >= 2 and len(lines[-1]) >= 16 and _is_prose_or_identifier(lines[-1]):
            lines.pop()
        if len(lines) < 2:
            continue
        if any(len(ln) < 16 or len(ln) % 4 != 0 or _is_prose_or_identifier(ln) for ln in lines[:-1]):
            continue
        joined = "".join(lines)
        if not _is_likely_base64_candidate(joined) or joined in seen_tokens:
            continue
        within_budget, decoded_ok = _inspect_base64_candidate(joined, spans, seen_spans, state)
        if not within_budget:
            return spans, True
        if decoded_ok:
            seen_tokens.add(joined)
            covered_ranges.append((m.start(), m.end()))

    for m in _BASE64_TOKEN_RE.finditer(text):
        start, end = m.start(), m.end()
        if any(s <= start and end <= e for s, e in covered_ranges):
            continue
        token = m.group(0)
        if not _is_likely_base64_candidate(token) or token in seen_tokens:
            continue
        seen_tokens.add(token)
        within_budget, _ = _inspect_base64_candidate(token, spans, seen_spans, state)
        if not within_budget:
            return spans, True

    return spans, state["incomplete"]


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
