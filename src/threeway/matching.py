"""The three-way match. No AI here: the same invoice always gets the same answer.

An invoice is approved only when every check passes. Anything missing or unclear goes to a person.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from difflib import SequenceMatcher

from .erp import Erp, norm
from .models import (
    BLOCKING,
    Code,
    Decision,
    Invoice,
    LineMatch,
    MatchResult,
    PostedInvoice,
    Problem,
    PurchaseOrder,
)


@dataclass(frozen=True)
class Policy:
    price_percent: Decimal = Decimal("2")  # allowed rise over the ordered price
    price_cap: Decimal = Decimal("50")  # and the most that rise may add to one line
    rounding: Decimal = Decimal("0.05")  # difference allowed in sums
    description_score: float = 0.80  # how alike two descriptions must be without an item code


def _text(value: Decimal) -> str:
    return f"{value.normalize():f}"


def find_order_line(sku: str | None, description: str, order: PurchaseOrder, minimum: float):
    """Match on item code. Use the description only when the invoice prints no code."""
    if sku:
        return next((x for x in order.lines if norm(x.sku) == norm(sku)), None)
    ranked = sorted(
        (
            (SequenceMatcher(None, description.lower(), x.description.lower()).ratio(), i)
            for i, x in enumerate(order.lines)
        ),
        reverse=True,
    )
    if not ranked or ranked[0][0] < minimum:
        return None
    if len(ranked) > 1 and ranked[0][0] - ranked[1][0] < 0.05:
        return None  # two items fit equally well, so a person should choose
    return order.lines[ranked[0][1]]


def match(invoice: Invoice, erp: Erp, others: Iterable[PostedInvoice] = (), policy: Policy = Policy()) -> MatchResult:
    problems: list[Problem] = []
    rows: list[LineMatch] = []

    def add(code: Code, message: str, expected=None, found=None, line=None):
        problems.append(Problem(code=code, message=message, expected=expected, found=found, line=line))

    history = [*erp.posted, *others]
    vendor = erp.find_vendor(invoice.vendor_tax_id, invoice.vendor_name)

    if vendor is None:
        add(Code.UNKNOWN_VENDOR, "This supplier is not in the vendor list.", found=invoice.vendor_name)
    else:
        if not norm(invoice.bank_account):
            add(Code.NO_BANK, "No bank account was read. Check the invoice for changed payment details.")
        elif norm(invoice.bank_account) != norm(vendor.bank_account):
            add(
                Code.BANK_CHANGED,
                "The bank account differs from the one on file. Call the supplier on a known number.",
                vendor.bank_account,
                invoice.bank_account,
            )
        if any(
            p.vendor_id == vendor.vendor_id and norm(p.invoice_number) == norm(invoice.invoice_number) for p in history
        ):
            add(
                Code.DUPLICATE,
                "An invoice with this number from this supplier already exists.",
                found=invoice.invoice_number,
            )

    order = erp.order(invoice.po_number)
    if order is None:
        add(Code.MISSING_PO, "No matching purchase order was found.", found=invoice.po_number or "none printed")
    else:
        if vendor and vendor.vendor_id != order.vendor_id:
            add(
                Code.VENDOR_MISMATCH,
                "The purchase order belongs to a different supplier.",
                erp.vendors[order.vendor_id].name,
                invoice.vendor_name,
            )
        if invoice.currency != order.currency:
            add(Code.CURRENCY, "The currency differs from the purchase order.", order.currency, invoice.currency)

    received = erp.received(order.po_number) if order else {}
    before: dict[str, Decimal] = defaultdict(Decimal)
    if order:
        for past in history:
            if past.vendor_id == order.vendor_id and norm(past.po_number) == norm(order.po_number):
                for item in past.lines:
                    before[item.sku] += item.quantity

    in_this_invoice: dict[str, Decimal] = defaultdict(Decimal)
    for number, line in enumerate(invoice.lines, 1):
        if abs(line.quantity * line.unit_price - line.amount) > policy.rounding:
            add(
                Code.TOTAL,
                f"Line {number}: quantity times price does not equal the line amount.",
                _text(line.quantity * line.unit_price),
                _text(line.amount),
                number,
            )
        ordered = find_order_line(line.sku, line.description, order, policy.description_score) if order else None
        row = LineMatch(
            line=number, description=line.description, sku=line.sku, billed=line.quantity, billed_price=line.unit_price
        )
        rows.append(row)
        if order is None:
            continue
        if ordered is None:
            add(
                Code.UNKNOWN_ITEM,
                f"Line {number}: this item is not on the purchase order.",
                found=line.description,
                line=number,
            )
            continue
        sku = ordered.sku
        row.sku, row.ordered, row.order_price = sku, ordered.quantity, ordered.unit_price
        row.received, row.already_billed = received.get(sku, Decimal(0)), before[sku]

        rise = line.unit_price - ordered.unit_price
        if rise > ordered.unit_price * policy.price_percent / 100 or rise * line.quantity > policy.price_cap:
            add(
                Code.PRICE,
                f"Line {number}: the price is higher than ordered.",
                _text(ordered.unit_price),
                _text(line.unit_price),
                number,
            )
        in_this_invoice[sku] += line.quantity
        available = min(row.received, ordered.quantity) - before[sku]
        if in_this_invoice[sku] > available:
            add(
                Code.OVERBILLED,
                f"Line {number}: more is billed than was received and is still unbilled.",
                _text(max(available, Decimal(0))),
                _text(in_this_invoice[sku]),
                number,
            )

    line_sum = sum((x.amount for x in invoice.lines), Decimal(0))
    if abs(line_sum - invoice.subtotal) > policy.rounding:
        add(Code.TOTAL, "The lines do not add up to the subtotal.", _text(line_sum), _text(invoice.subtotal))
    if abs(invoice.subtotal + invoice.tax - invoice.total) > policy.rounding:
        add(
            Code.TOTAL,
            "Subtotal plus tax does not equal the total.",
            _text(invoice.subtotal + invoice.tax),
            _text(invoice.total),
        )
    if order:
        tax = (invoice.subtotal * order.tax_rate / 100).quantize(Decimal("0.01"))
        if abs(tax - invoice.tax) > policy.rounding:
            add(
                Code.TAX,
                f"The tax does not match the ordered rate of {_text(order.tax_rate)}%.",
                _text(tax),
                _text(invoice.tax),
            )

    codes = {p.code for p in problems}
    decision = Decision.BLOCK if codes & BLOCKING else Decision.REVIEW if codes else Decision.APPROVE
    return MatchResult(decision=decision, vendor_id=vendor.vendor_id if vendor else None, problems=problems, lines=rows)


def as_posted(invoice: Invoice, result: MatchResult) -> PostedInvoice | None:
    """What later invoices need to know about this one."""
    if not result.vendor_id:
        return None
    lines = [{"sku": r.sku, "quantity": r.billed} for r in result.lines if r.sku and r.ordered is not None]
    return PostedInvoice(
        vendor_id=result.vendor_id, invoice_number=invoice.invoice_number, po_number=invoice.po_number, lines=lines
    )
