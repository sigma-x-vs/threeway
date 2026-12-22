"""Read-only view of purchasing records. Swap this class to connect a real ERP."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from .models import PostedInvoice, PurchaseOrder, Receipt, Vendor


def norm(value: str | None) -> str:
    """Compare identifiers without case, spaces or punctuation: 'inv 104-2' == 'INV-1042'."""
    return re.sub(r"[^A-Z0-9]", "", (value or "").upper())


def norm_name(value: str | None) -> str:
    words = re.sub(r"[^a-z0-9 ]", " ", (value or "").lower()).split()
    return " ".join(w for w in words if w not in {"ltd", "limited", "inc", "llc", "gmbh", "pvt", "co"})


class Erp:
    def __init__(self, vendors, orders, receipts, posted):
        self.vendors: dict[str, Vendor] = {v.vendor_id: v for v in vendors}
        self.orders: dict[str, PurchaseOrder] = {norm(o.po_number): o for o in orders}
        self.posted: list[PostedInvoice] = list(posted)
        self._receipts: dict[str, list[Receipt]] = defaultdict(list)
        for r in receipts:
            self._receipts[norm(r.po_number)].append(r)

    @classmethod
    def load(cls, path: Path) -> Erp:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(
            [Vendor(**x) for x in raw["vendors"]],
            [PurchaseOrder(**x) for x in raw["orders"]],
            [Receipt(**x) for x in raw["receipts"]],
            [PostedInvoice(**x) for x in raw["posted"]],
        )

    def order(self, po_number: str | None) -> PurchaseOrder | None:
        return self.orders.get(norm(po_number)) if po_number else None

    def receipts(self, po_number: str) -> list[Receipt]:
        return self._receipts.get(norm(po_number), [])

    def received(self, po_number: str) -> dict[str, Decimal]:
        total: dict[str, Decimal] = defaultdict(Decimal)
        for receipt in self.receipts(po_number):
            for line in receipt.lines:
                total[line.sku] += line.quantity
        return total

    def find_vendor(self, tax_id: str | None, name: str | None) -> Vendor | None:
        """The tax ID wins. A name is used only when the invoice shows no tax ID."""
        if norm(tax_id):
            return next((v for v in self.vendors.values() if norm(v.tax_id) == norm(tax_id)), None)
        if norm_name(name):
            return next((v for v in self.vendors.values() if norm_name(v.name) == norm_name(name)), None)
        return None
