from __future__ import annotations
import csv
import io
import re
from html.parser import HTMLParser
from typing import Any
from agents_for_everything.runner import AgentExecutionHelper, BaseAgentImplementation

# Tables in a known format are parsed by code in every mode, so every column survives verbatim
# (and instructions inside the text can't drop one). A model is only asked to build a table
# from prose, when no table format is found.

_SEPARATOR_CELL = re.compile(r"^:?-{2,}:?$|^-+$")


class _HTMLTable(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.rows: list[list[str]] = []
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag == "tr":
            self.rows.append([])
        elif tag in ("td", "th"):
            self._cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag in ("td", "th") and self._cell is not None:
            if not self.rows:
                self.rows.append([])
            self.rows[-1].append("".join(self._cell).strip())
            self._cell = None

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)


def _table(grid: list[list[str]]) -> dict[str, Any]:
    grid = [r for r in grid if any(c.strip() for c in r)]
    if not grid:
        return {"headers": [], "rows": []}
    headers = [h.strip() for h in grid[0]]
    rows = []
    for cells in grid[1:]:
        if all(_SEPARATOR_CELL.match(c.strip()) for c in cells if c.strip()):
            continue
        rows.append(dict(zip(headers, (c.strip() for c in cells))))
    return {"headers": headers, "rows": rows}


def _pipe_cells(line: str) -> list[str]:
    body = line.strip().strip("`")
    body = body[1:] if body.startswith("|") else body
    body = body[:-1] if body.endswith("|") and not body.endswith("\\|") else body
    return [c.replace("\\|", "|").strip() for c in re.split(r"(?<!\\)\|", body)]


def _fixed_width(lines: list[str]) -> dict[str, Any] | None:
    if len(lines) < 2 or not re.fullmatch(r"\s*-+(\s+-+)+\s*", lines[1]):
        return None
    spans = [m.span() for m in re.finditer(r"-+", lines[1])]
    bounds = [(start, spans[i + 1][0] if i + 1 < len(spans) else None) for i, (start, _) in enumerate(spans)]
    return _table([[line[a:b].strip() for a, b in bounds] for i, line in enumerate(lines) if i != 1])


def parse_table(text: str) -> dict[str, Any] | None:
    """Parse an HTML, Markdown, TSV, fixed-width or CSV table; None if the text holds no table."""
    if re.search(r"<table\b", text, re.I):
        parser = _HTMLTable()
        parser.feed(text)
        return _table(parser.rows)
    lines = [l for l in text.splitlines() if l.strip()]
    piped = [l for l in lines if l.strip().strip("`").startswith("|")]
    if piped:
        return _table([_pipe_cells(l) for l in piped])
    if len(lines) >= 2 and all("\t" in l for l in lines):
        return _table([l.split("\t") for l in lines])
    fixed = _fixed_width(lines)
    if fixed is not None:
        return fixed
    if len(lines) >= 2 and "," in lines[0]:
        grid = list(csv.reader(io.StringIO("\n".join(lines))))
        # Same column count on every line, short header cells, no sentences: CSV, not prose with commas.
        if len({len(r) for r in grid}) == 1 and all(len(h) <= 40 for h in grid[0]) and not any(
            re.search(r"[.!?]\s*$", l) for l in lines
        ):
            return _table(grid)
    loose = [l for l in lines if "|" in l]
    if len(loose) >= 2:
        return _table([_pipe_cells(l) for l in loose])
    return None


class TableExtractorAgent(BaseAgentImplementation):
    def run(self, input_data: dict[str, Any], runner: AgentExecutionHelper) -> dict[str, Any]:
        text = str(input_data["text"])
        parsed = parse_table(text)
        if parsed is not None:
            return parsed
        if runner.provider.config.name == "mock" or not text.strip():
            return {"headers": [], "rows": []}
        out = runner.complete({"text": text})
        headers = [str(h).strip() for h in out.get("headers") or [] if str(h).strip()]
        rows = []
        for row in out.get("rows") or []:
            if isinstance(row, list):
                row = dict(zip(headers, row))
            if isinstance(row, dict) and headers:
                rows.append({h: str(row.get(h, "")).strip() for h in headers})
        return {"headers": headers, "rows": rows}
