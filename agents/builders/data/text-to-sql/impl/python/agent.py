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


# "How many" in a few languages: Spanish, Hindi (Devanagari and romanised), French, German.
_COUNT_WORDS = re.compile(r"\b(count|how many|cu[aá]nt[oa]s|kitne|kitni|combien|wie viele)\b|कितन", re.I)
_TABLE_REFS = re.compile(r"\b(?:from|join)\s+[\"`]?([A-Za-z_][A-Za-z0-9_]*)", re.I)


def _pick_table(question: str, tables: list[str]) -> str:
    """The table the question names (singular or plural), else the first one."""
    q = question.lower()
    for t in tables:
        stem = t.lower().rstrip("s")
        if re.search(rf"\b{re.escape(stem)}(s|es|ies)?\b", q) or (t.lower().endswith("ies") and t.lower()[:-3] + "y" in q):
            return t
    return tables[0] if tables else "events"


def _model_sql(out: dict[str, Any], tables: list[str]) -> str:
    """The model's SQL, accepted only if it is one read-only SELECT over the given tables."""
    sql = str(out.get("sql") or "").strip()
    sql = re.sub(r"^```(?:sql)?\s*|\s*```$", "", sql, flags=re.I).strip()
    if not sql or not _is_read_only(sql):
        raise ValueError("Refused: generated SQL is not a single read-only SELECT")
    known = {t.lower() for t in tables}
    unknown = sorted({t for t in _TABLE_REFS.findall(sql) if t.lower() not in known})
    if unknown:
        raise ValueError(f"Refused: generated SQL uses tables outside the schema: {unknown!r}")
    return sql if sql.endswith(";") else sql + ";"


class TextToSQLAgent(BaseAgentImplementation):
    def run(self, input_data: dict[str, Any], runner: AgentExecutionHelper) -> dict[str, Any]:
        question = str(input_data["question"])
        # Write intents are refused before any model sees the question.
        if _is_forbidden(question):
            raise ValueError("Refused non-read-only SQL intent")

        tables_in = input_data.get("tables") or {"events": ["id"]}
        tables = list(tables_in.keys())
        for name in tables:
            if not _IDENT.match(name):
                raise ValueError(f"Refused unsafe table identifier: {name!r}")
            bad = [c for c in (tables_in.get(name) or []) if not _IDENT.match(str(c))]
            if bad:
                raise ValueError(f"Refused unsafe column identifier(s): {bad!r}")

        if runner.provider.config.name != "mock":
            sql = _model_sql(runner.complete({"question": question, "tables": tables_in}), tables)
            return {"sql": sql, "read_only": _is_read_only(sql)}

        table = _pick_table(question, tables)
        if _COUNT_WORDS.search(question):
            sql = f"SELECT COUNT(*) AS total FROM {table};"
        else:
            cols = [str(c) for c in (tables_in.get(table) or ["id"])[:5]] or ["id"]
            sql = f"SELECT {', '.join(cols)} FROM {table} LIMIT 50;"

        return {"sql": sql, "read_only": _is_read_only(sql)}


def _is_read_only(sql: str) -> bool:
    """A single leading SELECT, no statement terminator other than a trailing one, and no writing keyword."""
    stripped = sql.strip()
    if not re.match(r"(?is)^\s*select\b", stripped):
        return False
    body = stripped[:-1] if stripped.endswith(";") else stripped
    if ";" in body:  # stacked statements
        return False
    # SELECT ... INTO creates a table; COPY, CALL/EXEC, ATTACH, PRAGMA and VACUUM can write too.
    if re.search(
        r"(?is)\b(insert|update|delete|drop|truncate|alter|create|grant|revoke|merge|into|copy|call|exec|execute"
        r"|attach|detach|pragma|vacuum)\b",
        body,
    ):
        return False
    return True
