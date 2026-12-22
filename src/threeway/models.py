"""Data shapes shared by every part of the system. Money is always Decimal, never float."""

from __future__ import annotations

from decimal import Decimal
from enum import StrEnum
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

Money = Annotated[Decimal, Field(max_digits=14, decimal_places=4, allow_inf_nan=False)]
Quantity = Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=3, allow_inf_nan=False)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class InvoiceLine(Strict):
    sku: str | None = None
    description: str = Field(min_length=1, max_length=300)
    quantity: Quantity
    unit_price: Money = Field(ge=0)
    amount: Money = Field(ge=0)


class Invoice(Strict):
    invoice_number: str = Field(min_length=1, max_length=60)
    vendor_name: str = Field(min_length=1, max_length=200)
    vendor_tax_id: str | None = None
    po_number: str | None = None
    invoice_date: str | None = None
    currency: str = Field(pattern=r"^[A-Z]{3}$")
    bank_account: str | None = None
    lines: list[InvoiceLine] = Field(min_length=1, max_length=200)
    subtotal: Money = Field(ge=0)
    tax: Money = Field(ge=0)
    total: Money = Field(gt=0)


class Vendor(Strict):
    vendor_id: str
    name: str
    tax_id: str
    bank_account: str


class OrderLine(Strict):
    sku: str
    description: str
    quantity: Quantity
    unit_price: Money


class PurchaseOrder(Strict):
    po_number: str
    vendor_id: str
    currency: str
    tax_rate: Decimal
    lines: list[OrderLine]


class ReceiptLine(Strict):
    sku: str
    quantity: Quantity


class Receipt(Strict):
    receipt_number: str
    po_number: str
    lines: list[ReceiptLine]


class PostedInvoice(Strict):
    """An invoice that is already accepted or waiting, used to find duplicates and overbilling."""

    vendor_id: str
    invoice_number: str
    po_number: str | None = None
    lines: list[ReceiptLine] = []


class Code(StrEnum):
    UNREADABLE = "UNREADABLE"
    UNKNOWN_VENDOR = "UNKNOWN_VENDOR"
    VENDOR_MISMATCH = "VENDOR_MISMATCH"
    BANK_CHANGED = "BANK_CHANGED"
    NO_BANK = "NO_BANK"
    DUPLICATE = "DUPLICATE"
    MISSING_PO = "MISSING_PO"
    CURRENCY = "CURRENCY"
    UNKNOWN_ITEM = "UNKNOWN_ITEM"
    PRICE = "PRICE"
    OVERBILLED = "OVERBILLED"
    TAX = "TAX"
    TOTAL = "TOTAL"


class Decision(StrEnum):
    APPROVE = "approve"
    REVIEW = "review"
    BLOCK = "block"


# Problems that suggest fraud or paying twice. Everything else goes to normal review.
BLOCKING = {Code.VENDOR_MISMATCH, Code.BANK_CHANGED, Code.DUPLICATE}


class Problem(Strict):
    code: Code
    message: str
    expected: str | None = None
    found: str | None = None
    line: int | None = None


class LineMatch(Strict):
    """One row of the comparison a reviewer sees."""

    line: int
    description: str
    sku: str | None = None
    ordered: Decimal | None = None
    received: Decimal | None = None
    already_billed: Decimal | None = None
    billed: Decimal
    order_price: Decimal | None = None
    billed_price: Decimal


class MatchResult(Strict):
    decision: Decision
    vendor_id: str | None = None
    problems: list[Problem] = []
    lines: list[LineMatch] = []
