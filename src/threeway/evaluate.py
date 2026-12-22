"""Measure a reader on the test set. Development and unseen layouts are always reported apart."""

from __future__ import annotations

import json
import math
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path

from .erp import Erp, norm
from .extraction import Reader
from .matching import match
from .models import Decision, Invoice
from .pipeline import process

HEADER = ("invoice_number", "vendor_name", "vendor_tax_id", "po_number", "currency", "bank_account")
SUMS = ("subtotal", "tax", "total")


def interval(good: int, total: int) -> tuple[float, float]:
    """95% Wilson interval."""
    if not total:
        return 0.0, 0.0
    z, p = 1.96, good / total
    centre = (p + z * z / (2 * total)) / (1 + z * z / total)
    half = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / (1 + z * z / total)
    return max(0.0, centre - half), min(1.0, centre + half)


def count_fields(got: Invoice | None, want: dict) -> tuple[int, int]:
    """Correct fields and total fields. Every line counts as quantity, price and amount."""
    total = len(HEADER) + len(SUMS) + 3 * len(want["lines"])
    if got is None:
        return 0, total
    good = sum(norm(getattr(got, f)) == norm(want[f]) for f in HEADER) + sum(
        getattr(got, f) == Decimal(want[f]) for f in SUMS
    )
    if len(got.lines) == len(want["lines"]):
        for a, b in zip(got.lines, want["lines"], strict=True):
            good += sum(getattr(a, f) == Decimal(b[f]) for f in ("quantity", "unit_price", "amount"))
    return good, total


def run(data: Path, reader: Reader | None, split: str | None = None, workers=4) -> dict:
    """reader=None gives the matcher the correct fields, which tests the rules on their own."""
    data = Path(data)
    erp = Erp.load(data / "erp.json")
    cases = [c for c in json.loads((data / "cases.json").read_text(encoding="utf-8")) if split in (None, c["split"])]

    def one(case: dict) -> dict:
        start = time.perf_counter()
        if reader is None:
            invoice = Invoice(**case["fields"])
            result = match(invoice, erp)
        else:
            invoice, result = process((data / "invoices" / case["file"]).read_bytes(), reader, erp)
        good, total = count_fields(invoice, case["fields"])
        return {
            "file": case["file"],
            "split": case["split"],
            "layout": case["layout"],
            "scenario": case["scenario"],
            "want": case["decision"],
            "got": result.decision.value,
            "want_problems": case["problems"],
            "got_problems": sorted({p.code.value for p in result.problems}),
            "read": invoice is not None,
            "fields_good": good,
            "fields_total": total,
            "seconds": round(time.perf_counter() - start, 3),
        }

    with ThreadPoolExecutor(workers) as pool:
        rows = list(pool.map(one, cases))
    groups = defaultdict(list)
    for row in rows:
        groups[row["split"]].append(row)
    return {
        "reader": getattr(reader, "name", "correct fields"),
        "summary": {k: summarise(v) for k, v in groups.items()},
        "rows": rows,
    }


def summarise(rows: list[dict]) -> dict:
    n = len(rows)
    right = sum(r["want"] == r["got"] for r in rows)
    should_stop = [r for r in rows if r["want"] != Decision.APPROVE]
    wrong = [r for r in should_stop if r["got"] == Decision.APPROVE]
    clean = [r for r in rows if r["want"] == Decision.APPROVE]
    automatic = sum(r["got"] == Decision.APPROVE for r in clean)
    return {
        "invoices": n,
        "fields": sum(r["fields_good"] for r in rows) / sum(r["fields_total"] for r in rows),
        "read": sum(r["read"] for r in rows),
        "decisions": right / n,
        "decisions_ci": interval(right, n),
        "problems_exact": sum(sorted(r["want_problems"]) == r["got_problems"] for r in rows) / n,
        "wrong_approvals": len(wrong),
        "should_stop": len(should_stop),
        "wrong_approvals_ci": interval(len(wrong), len(should_stop)),
        "straight_through": automatic,
        "clean": len(clean),
        "median_seconds": sorted(r["seconds"] for r in rows)[n // 2],
        "misses": dict(Counter(f"{r['scenario']}: {r['want']} -> {r['got']}" for r in rows if r["want"] != r["got"])),
    }


def markdown(reports: list[dict]) -> str:
    out = [
        "| Reader | Layouts | Fields correct | Right decision (95% CI) | Wrongly approved | Good invoices approved without a person |",
        "|---|---|---|---|---|---|",
    ]
    for report in reports:
        for split, label in (("dev", "Development A-C"), ("test", "Unseen D-F")):
            s = report["summary"].get(split)
            if s:
                low, high = s["decisions_ci"]
                out.append(
                    f"| {report['reader']} | {label} | {s['fields']:.1%} | {s['decisions']:.1%} ({low:.0%}-{high:.0%}) | "
                    f"{s['wrong_approvals']} of {s['should_stop']} | {s['straight_through']} of {s['clean']} |"
                )
    return "\n".join(out) + "\n"
