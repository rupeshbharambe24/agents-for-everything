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
_KEYWORDS = set(
    """select distinct from where and or not in is null like ilike between group by order asc desc limit offset
    having join inner left right full outer cross on as case when then else end union all exists true false
    interval day days month months year years week weeks hour hours minute minutes second seconds over partition
    filter nulls first last fetch next rows row only date time timestamp integer int bigint real numeric decimal
    text varchar char float double precision boolean""".split()
)
# Functions a read-only analytics query needs. Anything else (pg_read_file, dblink, load_extension,
# pg_sleep ...) is refused, even inside a SELECT.
_FUNCS = set(
    """count sum avg min max lower upper coalesce nullif round abs length trim substr substring concat cast
    date datetime strftime date_trunc extract now current_date current_timestamp""".split()
)
# Forms that read tables without FROM/JOIN (TABLE t, VALUES, LATERAL, WITH) are refused,
# so none of these words can appear, not even as an alias.
_RESERVED = re.compile(r"\b(table|lateral|values|with|recursive|returning|natural|using)\b", re.I)
_TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|\d+(?:\.\d+)?|::|\S")


def _check_identifiers(sql: str, schema: dict[str, list[str]]) -> None:
    """Refuse model SQL that uses any word outside keywords, allowed functions, the schema or its aliases."""
    if "--" in sql or "/*" in sql:
        raise ValueError("Refused: generated SQL contains a comment")
    # Only standard '...' literals (with '' for a quote) are understood below. Backslash escapes
    # (MySQL, E'...') and dollar quoting ($$...$$) could make the database read as code what this
    # check reads as a string, so they are refused.
    if "\\" in sql or "$" in sql:
        raise ValueError("Refused: generated SQL uses backslash escapes or dollar quoting")
    body = re.sub(r"'(?:[^']|'')*'", "''", sql)  # string literals can't name tables or functions
    if "'" in body.replace("''", ""):
        raise ValueError("Refused: generated SQL has an unbalanced string literal")
    if re.search(r"[\"`\[\]]", body):
        raise ValueError("Refused: generated SQL uses quoted identifiers")
    if m := _RESERVED.search(body):
        raise ValueError(f"Refused: generated SQL uses {m.group(0).upper()}, which is not allowed")
    tokens = _TOKEN.findall(body)
    words = [t.lower() for t in tokens]
    tables = {t.lower() for t in schema}
    columns = {str(c).lower() for cols in schema.values() for c in (cols or [])}
    is_word = [bool(re.match(r"[a-z_]", w)) for w in words]
    # Aliases: a word after AS, after a table name (FROM orders o) or after ")" (COUNT(*) total).
    aliases = {
        w for i, w in enumerate(words)
        if is_word[i] and i > 0 and w not in _KEYWORDS and w not in _FUNCS and (words[i - 1] in {"as", ")"} or words[i - 1] in tables)
    }
    known = _KEYWORDS | _FUNCS | tables | columns | aliases
    # FROM-list state per parenthesis depth. A FROM list stays open after ON until WHERE, GROUP,
    # ORDER, HAVING, LIMIT or UNION at the same depth, so "... ON a.id = b.id, t" still names a table.
    in_from = [False]
    table_paren: list[bool] = []  # for each open "(": was it opened where a table belongs?
    for i, w in enumerate(words):
        prev = words[i - 1] if i > 0 else ""
        table_slot = prev in {"from", "join"} or (prev == "," and in_from[-1]) or (prev == "(" and table_paren and table_paren[-1])
        if w == "(":
            # Where a table belongs, "(" may only open a subquery: parenthesised table lists and
            # joins ("FROM (a, b)") are refused outright rather than parsed.
            if table_slot and (i + 1 >= len(words) or words[i + 1] != "select"):
                raise ValueError("Refused: generated SQL uses a parenthesised table list; only subqueries are allowed")
            table_paren.append(table_slot)
            in_from.append(table_slot)
            continue
        if w == ")":
            if table_paren:
                table_paren.pop()
                in_from.pop()
            continue
        if w == "from":
            in_from[-1] = True
        elif w in {"select", "where", "group", "order", "having", "limit", "union"}:
            in_from[-1] = False
        if not is_word[i]:
            if table_slot and w != "(":
                raise ValueError(f"Refused: generated SQL has something other than a table after {prev.upper()}")
            continue
        # A table position must hold a real table (or start a subquery): an alias named like
        # another table can't stand in for it.
        if table_slot and w != "select" and w not in tables:
            raise ValueError(f"Refused: generated SQL reads a table outside the schema: {tokens[i]!r}")
        nxt = words[i + 1] if i + 1 < len(words) else ""
        if nxt == "(" and w not in _FUNCS and w not in _KEYWORDS:
            raise ValueError(f"Refused: generated SQL calls a function that is not allowed: {tokens[i]!r}")
        if nxt == "." and w not in tables and w not in aliases:
            raise ValueError(f"Refused: generated SQL references something outside the schema: {tokens[i]!r}")
        if w not in known:
            raise ValueError(f"Refused: generated SQL uses a name outside the schema: {tokens[i]!r}")


def _pick_table(question: str, tables: list[str]) -> str:
    """The table the question names (singular or plural), else the first one."""
    q = question.lower()
    for t in tables:
        stem = t.lower().rstrip("s")
        if re.search(rf"\b{re.escape(stem)}(s|es|ies)?\b", q) or (t.lower().endswith("ies") and t.lower()[:-3] + "y" in q):
            return t
    return tables[0] if tables else "events"


def _model_sql(out: dict[str, Any], schema: dict[str, list[str]]) -> str:
    """The model's SQL, accepted only if it is one read-only SELECT using nothing but the given schema."""
    sql = str(out.get("sql") or "").strip()
    sql = re.sub(r"^```(?:sql)?\s*|\s*```$", "", sql, flags=re.I).strip()
    if not sql or not _is_read_only(sql):
        raise ValueError("Refused: generated SQL is not a single read-only SELECT")
    _check_identifiers(sql, schema)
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
            sql = _model_sql(runner.complete({"question": question, "tables": tables_in}), tables_in)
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
