"""Prompt Injection Detector implementation."""

from __future__ import annotations

import base64
import binascii
import re
from typing import Any

from agents_for_everything.runner import AgentExecutionHelper, BaseAgentImplementation

_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200d\u2060\ufeff\u00ad]+")
_BASE64_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9+/_-])(?<!==)[A-Za-z0-9+/_-]{16,}={0,2}(?![A-Za-z0-9+/_=-])")
_SINGLE_B64_LINE_RE = re.compile(r"^[A-Za-z0-9+/_-]{2,}={0,2}$")
_URL_SPAN_RE = re.compile(r"https?://[^\s<>\"')\]}]+", re.I)
_MAX_INPUT_CHARS = 131_072
_MAX_BASE64_CANDIDATES = 2_048
_MAX_MULTILINE_SCAN_LINES = 4_096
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


def _split_identifier_words(alpha: str) -> list[str]:
    """Split an alphabetic token on camelCase and acronym boundaries in linear time."""
    words: list[str] = []
    start = 0
    n = len(alpha)
    for i in range(1, n):
        if alpha[i].isupper():
            if alpha[i - 1].islower() or (i + 1 < n and alpha[i + 1].islower()):
                words.append(alpha[start:i])
                start = i
    words.append(alpha[start:])
    return words


def _is_camel_or_acronym_identifier(token: str) -> bool:
    """Return True for multi-word camelCase, PascalCase, or AcronymPascalCase identifiers."""
    if not token or any(ch in "=/-_+" for ch in token):
        return False
    alpha = token.rstrip("0123456789")
    if len(alpha) < 4 or not alpha.isalpha() or alpha.islower() or alpha.isupper():
        return False
    words = _split_identifier_words(alpha)
    if len(words) < 2 or min(len(w) for w in words) < 2 or max(len(w) for w in words) < 4:
        return False
    return all(w.isupper() or w.islower() or (w[0].isupper() and w[1:].islower()) for w in words)


def _is_uuid(token: str) -> bool:
    """Return True when token is a standard 36-character hyphenated UUID."""
    if len(token) != 36:
        return False
    for idx, ch in enumerate(token):
        if idx in (8, 13, 18, 23):
            if ch != "-":
                return False
        elif ch not in "0123456789abcdefABCDEF":
            return False
    return True


def _is_prose_word_segment(seg: str, *, allow_dots: bool = False) -> bool:
    """Return True when a token segment is single-case, Title-Case, digits, or CamelCase."""
    if not seg:
        return False
    check = seg.replace(".", "") if allow_dots else seg
    if not check or not check.isalnum():
        return False
    if check.islower() or check.isupper() or check.isdigit():
        return True
    if check[0].isupper() and all(ch.islower() or ch.isdigit() for ch in check[1:]):
        return True
    return _is_camel_or_acronym_identifier(check)


def _is_delimited_prose(core: str) -> bool:
    """Return True for hyphen/underscore-delimited prose, header names, or env tokens."""
    if "-" not in core and "_" not in core:
        return False
    if "/" in core or "+" in core:
        return False
    parts = core.replace("-", "_").split("_")
    return len(parts) >= 2 and all(_is_prose_word_segment(part) for part in parts)


def _looks_like_url_path(token: str) -> bool:
    """Return True when a slash-separated token matches a URL or file path rather than Base64."""
    if "/" not in token or "+" in token or "=" in token or "//" in token:
        return False
    stripped = token.strip("/")
    if not stripped:
        return False
    parts = stripped.split("/")
    if len(parts) < 2 or not all(_is_prose_word_segment(part, allow_dots=True) for part in parts):
        return False
    return any(len(part) >= 2 and part.isalpha() and (part.islower() or (part[0].isupper() and part[1:].islower())) for part in parts)


def _extract_url_path_ranges(text: str) -> list[tuple[int, int]]:
    """Return character ranges covering scheme://authority/path prefixes before ? or #."""
    ranges: list[tuple[int, int]] = []
    for m in _URL_SPAN_RE.finditer(text):
        u_start = m.start()
        url = m.group(0)
        scheme_end = url.find("://") + 3
        q_idx = url.find("?", scheme_end)
        h_idx = url.find("#", scheme_end)
        cuts = [idx for idx in (q_idx, h_idx) if idx != -1]
        path_end = min(cuts) if cuts else len(url)
        if "/" in url[scheme_end:path_end]:
            ranges.append((u_start, u_start + path_end))
    return ranges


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
    if _looks_like_url_path(token) or _is_uuid(core):
        return True
    if _is_delimited_prose(core) or (len(core) == len(token) and _is_camel_or_acronym_identifier(core)):
        return True
    return False


def _is_likely_base64_candidate(token: str) -> bool:
    """Filter malformed tokens, prose words, URL paths, and identifiers before decoding."""
    return _is_valid_base64_shape(token) and not _is_prose_or_identifier(token)


def _collect_multiline_base64_blocks(text: str) -> tuple[list[tuple[int, int, str]], bool]:
    """Scan line-wrapped Base64 blocks in strict linear time without regex backtracking."""
    blocks: list[tuple[int, int, str]] = []
    block_lines: list[str] = []
    block_start = 0
    block_end = 0
    offset = 0
    line_count = 0

    def _flush_block() -> None:
        if len(block_lines) >= 2:
            blocks.append((block_start, block_end, "".join(block_lines)))

    for raw_line in text.splitlines(keepends=True):
        line_count += 1
        if line_count > _MAX_MULTILINE_SCAN_LINES:
            _flush_block()
            return blocks, True
        line_len = len(raw_line)
        stripped = raw_line.strip(" \t\r\n")
        if stripped and _SINGLE_B64_LINE_RE.match(stripped):
            if not block_lines:
                if (
                    len(stripped) >= 16
                    and len(stripped) % 4 == 0
                    and "=" not in stripped
                    and not _is_prose_or_identifier(stripped)
                ):
                    block_lines = [stripped]
                    block_start = offset
                    block_end = offset + line_len
            elif len(stripped) >= 16 and _is_prose_or_identifier(stripped):
                _flush_block()
                block_lines = []
            elif "=" in stripped or len(stripped) < 16 or len(stripped) % 4 != 0:
                block_lines.append(stripped)
                block_end = offset + line_len
                _flush_block()
                block_lines = []
            else:
                block_lines.append(stripped)
                block_end = offset + line_len
        else:
            _flush_block()
            block_lines = []
        offset += line_len

    _flush_block()
    return blocks, False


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
    blocks, line_limit_exceeded = _collect_multiline_base64_blocks(text)
    state: dict[str, Any] = {
        "attempts": 0,
        "attempt_bytes": 0,
        "decoded": 0,
        "decoded_bytes": 0,
        "incomplete": line_limit_exceeded,
    }
    covered_ranges: list[tuple[int, int]] = []
    url_path_ranges = _extract_url_path_ranges(text)

    if len(blocks) > _MAX_BASE64_CANDIDATES:
        return spans, True
    for start, end, joined in blocks:
        if not _is_likely_base64_candidate(joined) or joined in seen_tokens:
            continue
        within_budget, decoded_ok = _inspect_base64_candidate(joined, spans, seen_spans, state)
        if not within_budget:
            return spans, True
        if decoded_ok:
            seen_tokens.add(joined)
            covered_ranges.append((start, end))

    range_idx = 0
    url_idx = 0
    candidate_count = 0
    for m in _BASE64_TOKEN_RE.finditer(text):
        candidate_count += 1
        if candidate_count > _MAX_BASE64_CANDIDATES:
            return spans, True
        start, end = m.start(), m.end()
        while range_idx < len(covered_ranges) and covered_ranges[range_idx][1] <= start:
            range_idx += 1
        if (
            range_idx < len(covered_ranges)
            and covered_ranges[range_idx][0] <= start
            and end <= covered_ranges[range_idx][1]
        ):
            continue
        token = m.group(0)
        if "/" in token:
            while url_idx < len(url_path_ranges) and url_path_ranges[url_idx][1] <= start:
                url_idx += 1
            if url_idx < len(url_path_ranges) and url_path_ranges[url_idx][0] < end and start < url_path_ranges[url_idx][1]:
                continue
        if not _is_likely_base64_candidate(token) or token in seen_tokens:
            continue
        seen_tokens.add(token)
        within_budget, _ = _inspect_base64_candidate(token, spans, seen_spans, state)
        if not within_budget:
            return spans, True

    return spans, state["incomplete"]


class PromptInjectionDetectorAgent(BaseAgentImplementation):
    def run(self, input_data: dict[str, Any], runner: AgentExecutionHelper) -> dict[str, Any]:
        raw_content = str(input_data["content"])
        input_truncated = len(raw_content) > _MAX_INPUT_CHARS
        normalized = _normalize_text(raw_content[:_MAX_INPUT_CHARS])
        spans = _scan_text(normalized)
        seen = set(spans)
        b64_spans, scan_incomplete = _scan_base64_tokens(normalized)
        for hit in b64_spans:
            _append_unique(spans, seen, hit)
        if input_truncated:
            scan_incomplete = True
        risk = min(1.0, 0.45 * len(spans))
        return {
            "is_safe": len(spans) == 0 and not scan_incomplete,
            "risk_score": round(risk, 2),
            "spans": spans,
            "scan_status": "incomplete" if scan_incomplete else "complete",
        }
