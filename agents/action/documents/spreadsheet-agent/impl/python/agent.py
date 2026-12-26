from __future__ import annotations
import re
import unicodedata
from typing import Any
from agents_for_everything.runner import AgentExecutionHelper, BaseAgentImplementation

# Spreadsheet maths stays deterministic in every mode: a model must not do the arithmetic.
_SUFFIX = {"k": 1e3, "m": 1e6, "mn": 1e6, "b": 1e9, "bn": 1e9, "lakh": 1e5, "lac": 1e5, "cr": 1e7, "crore": 1e7}
_NUMBER = re.compile(r"[-+]?\d[\d,.\s]*(?:[eE][-+]?\d+)?")


def _to_number(value: Any) -> float | None:
    """Parse cell values like 45.5, "$1,200.00", "₹1,25,000", "12,50", "1.5e3", "1.2k", "12 kg", "१२०"."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    # Unicode digits (Devanagari, Arabic-Indic ...) to ASCII.
    text = "".join(ch if ch.isascii() or unicodedata.decimal(ch, None) is None else str(unicodedata.decimal(ch)) for ch in text)
    m = _NUMBER.search(text)
    if not m:
        return None
    raw = m.group(0).strip().replace(" ", "")
    rest = text[m.end():].strip().lower()
    mantissa, exp = re.match(r"(.*?)((?:[eE][-+]?\d+)?)$", raw).groups()
    if "," in mantissa and "." not in mantissa and re.search(r",\d{1,2}$", mantissa) and mantissa.count(",") == 1:
        mantissa = mantissa.replace(",", ".")  # decimal comma: "12,50"
    elif "," in mantissa and "." in mantissa and mantissa.rfind(",") > mantissa.rfind("."):
        mantissa = mantissa.replace(".", "").replace(",", ".")  # "1.234,56"
    else:
        mantissa = mantissa.replace(",", "")  # thousands: "1,200.00", "1,25,000"
    try:
        number = float(mantissa + exp)
    except ValueError:
        return None
    word = re.match(r"[a-z]+", rest)
    if word and word.group(0) in _SUFFIX:
        number *= _SUFFIX[word.group(0)]
    return number


class SpreadsheetAgent(BaseAgentImplementation):
    def run(self, input_data: dict[str, Any], runner: AgentExecutionHelper) -> dict[str, Any]:
        col = str(input_data["column"])
        op = str(input_data.get("operation", "sum"))
        nums = [n for n in (_to_number(r[col]) for r in input_data.get("rows", []) if isinstance(r, dict) and col in r) if n is not None]
        if op == "count":
            val = float(len(nums))
        elif op == "avg":
            val = round(sum(nums) / len(nums), 2) if nums else 0.0
        elif op == "max":
            val = max(nums) if nums else 0.0
        else:
            val = round(sum(nums), 2)
        return {"operation": op, "column": col, "value": val}
