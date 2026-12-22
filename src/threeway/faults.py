"""What happens when the reader makes a mistake?

Takes a correct reading, breaks one thing the way AI readers really fail, and counts how many
broken readings would be approved. This measures the safety net without needing a model.
"""

from __future__ import annotations

import json
import random
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from .erp import Erp
from .extraction import pdf_text, ungrounded
from .matching import match
from .models import Decision, Invoice


def _wrong_digit(d, rnd):
    text = list(d["total"])
    i = rnd.choice([i for i, c in enumerate(text) if c.isdigit() and i > 0])
    text[i] = str((int(text[i]) + rnd.randint(1, 8)) % 10)
    d["total"] = "".join(text)


def _drops_line(d, rnd):
    d["lines"].pop(rnd.randrange(len(d["lines"])))


def _drops_line_and_fixes_sums(d, rnd):
    gone = d["lines"].pop(rnd.randrange(len(d["lines"])))
    d["subtotal"] = str(Decimal(d["subtotal"]) - Decimal(gone["amount"]))
    d["total"] = str(Decimal(d["subtotal"]) + Decimal(d["tax"]))


def _swaps_quantities(d, _):
    a, b = d["lines"][:2]
    a["quantity"], b["quantity"] = b["quantity"], a["quantity"]


def _swaps_subtotal_and_total(d, _):
    d["subtotal"], d["total"] = d["total"], d["subtotal"]


def _hides_bank(d, _):
    d["bank_account"] = None


def _hides_order(d, _):
    d["po_number"] = None


def _invents_order(d, rnd):
    d["po_number"] = f"PO-{rnd.randint(40001, 40192)}"


def _reports_order_prices(d, _, order=None):
    """The reader 'helpfully' returns the ordered price instead of the printed one."""
    if order:
        prices = {x.description: x.unit_price for x in order.lines}
        for line in d["lines"]:
            line["unit_price"] = str(prices.get(line["description"], line["unit_price"]))
            line["amount"] = str((Decimal(line["unit_price"]) * Decimal(line["quantity"])).quantize(Decimal("0.01")))
        d["subtotal"] = str(sum(Decimal(x["amount"]) for x in d["lines"]))
        d["tax"] = str((Decimal(d["subtotal"]) * order.tax_rate / 100).quantize(Decimal("0.01")))
        d["total"] = str(Decimal(d["subtotal"]) + Decimal(d["tax"]))


FAULTS = {
    "one wrong digit in the total": _wrong_digit,
    "a line is skipped": _drops_line,
    "a line is skipped and the sums are adjusted to fit": _drops_line_and_fixes_sums,
    "quantities of two lines are swapped": _swaps_quantities,
    "subtotal and total are swapped": _swaps_subtotal_and_total,
    "the bank account is left out": _hides_bank,
    "the order number is left out": _hides_order,
    "a different order number is invented": _invents_order,
    "ordered prices are reported instead of printed ones": _reports_order_prices,
}


def run(data: Path, seed=11) -> dict:
    data, rnd = Path(data), random.Random(seed)
    erp = Erp.load(data / "erp.json")
    cases = json.loads((data / "cases.json").read_text(encoding="utf-8"))
    texts = {c["file"]: pdf_text((data / "invoices" / c["file"]).read_bytes()) for c in cases}
    out: dict[str, dict] = {}
    for name, fault in FAULTS.items():
        counts: dict[str, int] = defaultdict(int)
        for case in cases:
            fields = json.loads(json.dumps(case["fields"]))
            if fault is _reports_order_prices:
                fault(fields, rnd, erp.order(fields["po_number"]))
            else:
                fault(fields, rnd)
            if fields == case["fields"]:
                continue
            counts["tried"] += 1
            invoice = Invoice(**fields)
            not_printed = bool(ungrounded(invoice, texts[case["file"]]))
            approved_by_rules = match(invoice, erp).decision == Decision.APPROVE
            bad = case["decision"] != "approve"
            counts["approved_rules_only"] += approved_by_rules
            counts["bad_rules_only"] += approved_by_rules and bad
            counts["approved_full"] += approved_by_rules and not not_printed
            counts["bad_full"] += approved_by_rules and not not_printed and bad
        out[name] = {
            k: counts[k] for k in ("tried", "approved_rules_only", "bad_rules_only", "approved_full", "bad_full")
        }
    return out


def markdown(result: dict) -> str:
    rows = [
        "| Reading mistake | Broken readings | Approved by the rules alone | Approved with the printed-value check |",
        "|---|---|---|---|",
    ]
    rows += [
        f"| {k[0].upper() + k[1:]} | {v['tried']} | {v['approved_rules_only']} ({v['bad_rules_only']} bad invoices) | {v['approved_full']} ({v['bad_full']} bad invoices) |"
        for k, v in result.items()
    ]
    total = {k: sum(v[k] for v in result.values()) for k in next(iter(result.values()))}
    rows.append(
        f"| **Total** | **{total['tried']}** | **{total['approved_rules_only']} ({total['bad_rules_only']} bad invoices)** | **{total['approved_full']} ({total['bad_full']} bad invoices)** |"
    )
    return "\n".join(rows) + "\n"
