"""Knowledge Ingestor implementation."""

from __future__ import annotations

import re
from typing import Any

from agents_for_everything.runner import AgentExecutionHelper, BaseAgentImplementation

# Chunking is deterministic in every mode: the same document must always produce the same
# chunk ids, or re-ingesting it would orphan stored vectors.
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$")
_SENTENCE_END = re.compile(r"(?<=[.!?\u0964])\s+")


def _sections(content: str) -> list[tuple[str | None, str]]:
    """Split on Markdown headings; each section keeps its heading line."""
    sections: list[tuple[str | None, list[str]]] = [(None, [])]
    for line in content.splitlines():
        m = _HEADING.match(line)
        if m:
            sections.append((m.group(1), [line.strip()]))
        else:
            sections[-1][1].append(line)
    return [(h, " ".join(" ".join(lines).split())) for h, lines in sections if " ".join(lines).strip()]


def _units(text: str) -> list[str]:
    """Sentences, with a "Q: ..." question kept together with its "A: ..." answer."""
    units: list[str] = []
    for sentence in (s.strip() for s in _SENTENCE_END.split(text) if s.strip()):
        if units and re.match(r"A\s*:", sentence) and re.match(r"Q\s*:", units[-1]):
            units[-1] = f"{units[-1]} {sentence}"
        else:
            units.append(sentence)
    return units


def _fit(unit: str, size: int) -> list[str]:
    """A unit longer than the chunk size, split on word boundaries (words are never cut unless longer than a chunk)."""
    if len(unit) <= size:
        return [unit]
    pieces, current = [], ""
    for word in unit.split():
        while len(word) > size:
            if current:
                pieces.append(current)
                current = ""
            pieces.append(word[:size])
            word = word[size:]
        if current and len(current) + 1 + len(word) > size:
            pieces.append(current)
            current = word
        else:
            current = f"{current} {word}".strip()
    if current:
        pieces.append(current)
    return pieces


def _pack(text: str, size: int) -> list[str]:
    chunks, current = [], ""
    for unit in _units(text):
        for piece in _fit(unit, size):
            if current and len(current) + 1 + len(piece) > size:
                chunks.append(current)
                current = piece
            else:
                current = f"{current} {piece}".strip()
    if current:
        chunks.append(current)
    return chunks


class KnowledgeIngestorAgent(BaseAgentImplementation):
    def run(self, input_data: dict[str, Any], runner: AgentExecutionHelper) -> dict[str, Any]:
        chunk_size = max(1, int(input_data.get("chunk_size", 400)))
        chunks: list[dict[str, Any]] = []
        for d_idx, doc in enumerate(input_data.get("documents", [])):
            doc_id = doc.get("id") or f"doc-{d_idx + 1}"
            title = doc.get("title") or doc_id
            content = str(doc.get("content", "")).strip()
            if not content:
                continue
            if len(content) <= chunk_size:
                parts: list[tuple[str | None, str]] = [(None, content)]  # fits: keep it verbatim
            else:
                parts = [(h, piece) for h, text in _sections(content) for piece in _pack(text, chunk_size)]
            for heading, piece in parts:
                chunk = {"chunk_id": f"{doc_id}#{len(chunks)+1}", "doc_id": doc_id, "title": title, "content": piece}
                if heading:
                    chunk["section"] = heading
                chunks.append(chunk)
        return {"chunks": chunks, "count": len(chunks)}
