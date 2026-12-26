from __future__ import annotations
import re
from html.parser import HTMLParser
from typing import Any
from agents_for_everything.runner import AgentExecutionHelper, BaseAgentImplementation

# Section detection is structural, so it is done by code in every mode: headings come out
# verbatim, and text inside the document (HTML comments included) can't hide or add one.


class _HTMLHeadings(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.headings: list[str] = []
        self._buf: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if re.fullmatch(r"h[1-6]", tag):
            self._buf = []

    def handle_endtag(self, tag: str) -> None:
        if re.fullmatch(r"h[1-6]", tag) and self._buf is not None:
            text = " ".join("".join(self._buf).split())
            if text:
                self.headings.append(text)
            self._buf = None

    def handle_data(self, data: str) -> None:
        if self._buf is not None:
            self._buf.append(data)


_ATX = re.compile(r"^\s{0,3}#{1,6}\s+(.*?)(?:\s+#+)?\s*$")
_SETEXT_RULE = re.compile(r"^\s*(=+|-+)\s*$")
_STYLE_HINT = re.compile(r"^\s*heading\s*\d\s*:\s*(.+?)\s*$", re.I)
_BOLD_LINE = re.compile(r"^\s*(?:\*\*|__)(.+?)(?:\*\*|__)\s*$")
_PAGE_NOISE = re.compile(r"^\s*(page\s+\d+(\s+of\s+\d+)?|\d+\s*/\s*\d+)\s*$", re.I)


def _marked_headings(lines: list[str]) -> list[str]:
    """Headings that are marked up: # ATX (open or closed), setext underlines, style hints, bold lines."""
    out = []
    for i, line in enumerate(lines):
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        if m := _ATX.match(line):
            out.append(m.group(1).strip())
        elif line.strip() and _SETEXT_RULE.match(nxt) and len(nxt.strip()) >= 3:
            out.append(line.strip())
        elif m := _STYLE_HINT.match(line) or _BOLD_LINE.match(line):
            out.append(m.group(1).strip())
    return out


def _plain_headings(lines: list[str]) -> list[str]:
    """For plain text (PDF, OCR): short lines without end punctuation that introduce more text."""
    out = []
    content = [l.strip() for l in lines if l.strip() and not _PAGE_NOISE.match(l)]
    for i, line in enumerate(content[:-1]):
        if len(line) <= 60 and len(line.split()) <= 6 and not re.search(r"[.!?,;:]$", line):
            out.append(line)
    return out


def sections_of(markdown: str) -> list[str]:
    if re.search(r"<h[1-6]\b", markdown, re.I):
        parser = _HTMLHeadings()
        parser.feed(markdown)
        if parser.headings:
            return parser.headings
    lines = markdown.splitlines()
    return _marked_headings(lines) or _plain_headings(lines)


class DocumentParserAgent(BaseAgentImplementation):
    def run(self, input_data: dict[str, Any], runner: AgentExecutionHelper) -> dict[str, Any]:
        res = runner.call_tool("afe/documents", {"document": input_data["document"]})
        md = str(res.get("markdown", ""))
        return {"markdown": md, "sections": sections_of(md) or ["Body"], "char_count": len(md)}
