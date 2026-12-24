from __future__ import annotations
import re
from typing import Any
from agents_for_everything.runner import AgentExecutionHelper, BaseAgentImplementation

# A valid SQL identifier (table or column name). Anything else is rejected rather
# than interpolated, so a "column" like `amount; DROP TABLE orders; --` can't smuggle SQL.
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

# Write / DDL / DCL intents to refuse. Each requires the verb AND its SQL operand so that
# a read question which merely mentions a verb ("how many rows did the job insert into the
# audit table") is not falsely refused. `insert into` must be followed by an identifier,
# not an English article.
_FORBIDDEN = [
    re.compile(r"\bdrop\s+(table|database|schema|view|index)\b"),
    re.compile(r"\btruncate\b"),
    re.compile(r"\bdelete\s+from\b"),
    re.compile(r"\binsert\s+into\s+(?!the\b|a\b|an\b)[A-Za-z_\"']"),
    re.compile(r"\bupdate\s+[A-Za-z_][\w\"']*\s+set\b"),
    re.compile(r"\balter\s+table\b"),
    re.compile(r"\bcreate\s+(table|database|index|view)\b"),
    re.compile(r"\b(grant|revoke)\s+(all|select|insert|update|delete|usage|execute|references|privileges|role)\b"),
    re.compile(r"\bmerge\s+into\b"),
]

# Plain-English paraphrases of a destructive write ("remove/erase/wipe all rows").
_FORBIDDEN_NL = re.compile(
    r"\b(remove|erase|wipe|clear|purge)\b.*\b(all\s+)?(rows|records|entries|data)\b"
)


def _is_forbidden(question: str) -> bool:
    q = re.sub(r"\s+", " ", question).strip().lower()
    if _FORBIDDEN_NL.search(q):
        return True
    return any(pat.search(q) for pat in _FORBIDDEN)


class TextToSQLAgent(BaseAgentImplementation):
    def run(self, input_data: dict[str, Any], runner: AgentExecutionHelper) -> dict[str, Any]:
        question = str(input_data["question"])
        if _is_forbidden(question):
            raise ValueError("Refused non-read-only SQL intent")

        tables_in = input_data.get("tables") or {"events": ["id"]}
        tables = list(tables_in.keys())
        table = tables[0] if tables else "events"
        if not _IDENT.match(table):
            raise ValueError(f"Refused unsafe table identifier: {table!r}")

        q = question.lower()
        if "count" in q or "how many" in q:
            sql = f"SELECT COUNT(*) AS total FROM {table};"
        else:
            raw_cols = (tables_in.get(table) or ["id"])[:5]
            safe_cols = [c for c in raw_cols if _IDENT.match(str(c))]
            if not safe_cols:
                raise ValueError("Refused: no valid column identifiers to select")
            if len(safe_cols) != len(raw_cols):
                bad = [c for c in raw_cols if not _IDENT.match(str(c))]
                raise ValueError(f"Refused unsafe column identifier(s): {bad!r}")
            sql = f"SELECT {', '.join(safe_cols)} FROM {table} LIMIT 50;"

        return {"sql": sql, "read_only": _is_read_only(sql)}


def _is_read_only(sql: str) -> bool:
    """A single leading SELECT and no statement terminator other than a trailing one."""
    stripped = sql.strip()
    if not re.match(r"(?is)^\s*select\b", stripped):
        return False
    body = stripped[:-1] if stripped.endswith(";") else stripped
    if ";" in body:  # stacked statements
        return False
    if re.search(r"(?is)\b(insert|update|delete|drop|truncate|alter|create|grant|revoke|merge)\b", body):
        return False
    return True
