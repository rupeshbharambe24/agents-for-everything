from __future__ import annotations
import re
from typing import Any
from agents_for_everything.runner import AgentExecutionHelper, BaseAgentImplementation

# Labels tolerate common OCR swaps ("Sub-T0tal", "G5T", "Vend0r") and Hindi labels.
_AMOUNT = r"(?:INR|USD|EUR|Rs\.?|\$|₹|€)?\s*([0-9][0-9,]*(?:\.[0-9]+)?)"
# "Label (5%) : amount", "Label @ 6%: amount", "Label ; amount" (OCR'd colons).
_SEP = r"\s*(?:\([^)\n]*\)|@\s*[\d.]+\s*%)?\s*[:;]\s*"
_SUBTOTAL = re.compile(r"^\W*(?:sub[\s-]?t[o0]ta[l1]|taxable\s+value|उप[\s-]?योग)" + _SEP + _AMOUNT, re.I | re.M)
_TAX = re.compile(r"^\W*(?:tax|[gc]?[s5]?g[s5]t|igst|utgst|vat|जीएसटी)" + _SEP + _AMOUNT, re.I | re.M)
_TOTAL = re.compile(r"^\W*(?:grand\s+)?(?:t[o0]ta[l1]|कुल)(?:\s+amount|\s+राशि)?(?:\s+payable|\s+due)?" + _SEP + _AMOUNT, re.I | re.M)
_LINE_ITEM = re.compile(r"^\W*line\s*\d+\s*:.*?([0-9][0-9,]*(?:\.[0-9]+)?)\s*$", re.I | re.M)
_VENDOR = re.compile(r"(?:V[e3]nd[o0]r|विक्रेता)\s*:\s*(.+)", re.I)
_INVOICE_NO = re.compile(
    r"(?:Invoice|बिल)\s*(?:No\.?|Number|#|संख्या)?\s*[:#]?\s*([A-Za-z0-9][A-Za-z0-9/-]*)", re.I)


def _num(raw: str) -> float:
    return float(raw.replace(",", ""))


def _to_float(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    m = re.search(r"-?[0-9][0-9,]*(?:\.[0-9]+)?", str(value or ""))
    return _num(m.group(0)) if m else None


def _rules(txt: str) -> dict[str, Any]:
    sub_m, tot_m = _SUBTOTAL.search(txt), _TOTAL.search(txt)
    taxes = [_num(m.group(1)) for m in _TAX.finditer(txt)]  # CGST + SGST add up
    items = [_num(m.group(1)) for m in _LINE_ITEM.finditer(txt)]
    vendor_m, inv_m = _VENDOR.search(txt), _INVOICE_NO.search(txt)
    return {
        "vendor": vendor_m.group(1).strip() if vendor_m else None,
        "invoice_number": inv_m.group(1) if inv_m else None,
        "subtotal": _num(sub_m.group(1)) if sub_m else (sum(items) if items else None),
        "tax": sum(taxes) if taxes else None,
        "total": _num(tot_m.group(1)) if tot_m else None,
    }


def _result(vendor: Any, invoice_number: Any, sub: float | None, tax: float | None, tot: float | None) -> dict[str, Any]:
    # The arithmetic check is always done here, never by a model.
    math_ok = abs((sub or 0.0) + (tax or 0.0) - tot) < 0.01 if (sub is not None and tot is not None) else True
    sub_v, tax_v = sub or 0.0, tax or 0.0
    return {"vendor": str(vendor).strip() if vendor else "Unknown Vendor",
            "invoice_number": str(invoice_number).strip() if invoice_number else "N/A",
            "subtotal": sub_v, "tax": tax_v, "total": tot if tot is not None else sub_v + tax_v, "math_valid": math_ok}


class InvoiceReceiptParserAgent(BaseAgentImplementation):
    def run(self, input_data: dict[str, Any], runner: AgentExecutionHelper) -> dict[str, Any]:
        txt = str(input_data["text"])
        found = _rules(txt)
        if runner.provider.config.name != "mock" and txt.strip():
            out = runner.complete({"text": txt})
            # Labelled values the rules read exactly win; the model fills in what they couldn't read.
            for key in ("vendor", "invoice_number"):
                if found[key] is None and str(out.get(key) or "").strip() not in {"", "N/A", "Unknown Vendor"}:
                    found[key] = str(out[key]).strip()
            for key in ("subtotal", "tax", "total"):
                if found[key] is None:
                    found[key] = _to_float(out.get(key))
        return _result(found["vendor"], found["invoice_number"], found["subtotal"], found["tax"], found["total"])
