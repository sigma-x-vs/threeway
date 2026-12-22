"""PDF in, decision out."""

from __future__ import annotations

from collections.abc import Iterable

from .erp import Erp
from .extraction import ExtractionError, Reader, extract
from .matching import match
from .models import Code, Decision, Invoice, MatchResult, PostedInvoice, Problem


def process(
    data: bytes, reader: Reader, erp: Erp, others: Iterable[PostedInvoice] = ()
) -> tuple[Invoice | None, MatchResult]:
    try:
        invoice = extract(data, reader)
    except ExtractionError as error:
        problem = Problem(code=Code.UNREADABLE, message=str(error))
        return None, MatchResult(decision=Decision.REVIEW, problems=[problem])
    return invoice, match(invoice, erp, others)
