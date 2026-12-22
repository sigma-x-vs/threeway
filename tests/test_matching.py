from decimal import Decimal

import pytest

from threeway import faults
from threeway.evaluate import interval, run
from threeway.extraction import RuleReader
from threeway.matching import as_posted, match
from threeway.models import Code, Decision, Invoice


def codes(result):
    return {p.code for p in result.problems}


def test_every_scenario_gets_the_right_decision_and_problems(data):
    for row in run(data, None)["rows"]:
        assert (row["got"], row["got_problems"]) == (row["want"], sorted(row["want_problems"])), row


def test_rule_reader_never_causes_a_wrong_approval(data):
    report = run(data, RuleReader())["summary"]
    assert report["dev"]["decisions"] == 1
    assert report["dev"]["wrong_approvals"] == report["test"]["wrong_approvals"] == 0


def test_no_broken_reading_is_approved(data):
    result = faults.run(data)
    assert set(result) == set(faults.FAULTS)
    assert all(v["tried"] > 0 and v["approved_full"] == 0 for v in result.values()), result


@pytest.mark.parametrize(("rise", "stopped"), [("0.0199", False), ("0.0201", True)])
def test_price_limit_is_two_percent(erp, pick, rise, stopped):
    data = pick("clean")["fields"]
    order = erp.order(data["po_number"])
    line = max(order.lines, key=lambda x: x.unit_price)
    line.unit_price, line.quantity = Decimal("100"), Decimal("1")
    order.lines[:] = [line]
    erp.receipts(order.po_number)[0].lines[:] = [
        type(erp.receipts(order.po_number)[0].lines[0])(sku=line.sku, quantity=1)
    ]
    price = Decimal("100") * (1 + Decimal(rise))
    tax = (price * order.tax_rate / 100).quantize(Decimal("0.01"))
    invoice = Invoice(
        **{
            **data,
            "lines": [
                {"sku": line.sku, "description": line.description, "quantity": 1, "unit_price": price, "amount": price}
            ],
            "subtotal": price,
            "tax": tax,
            "total": price + tax,
        }
    )
    assert (Code.PRICE in codes(match(invoice, erp))) is stopped


def test_same_item_on_two_lines_is_added_up(erp, pick):
    data = pick("clean")["fields"]
    line = data["lines"][0]
    subtotal = Decimal(data["subtotal"]) + Decimal(line["amount"])
    invoice = Invoice(**{**data, "lines": [*data["lines"], line], "subtotal": subtotal})
    assert Code.OVERBILLED in codes(match(invoice, erp))


def test_an_invoice_still_waiting_counts_as_a_duplicate(erp, pick):
    invoice = Invoice(**pick("clean")["fields"])
    first = match(invoice, erp)
    assert first.decision == Decision.APPROVE
    second = match(invoice, erp, [as_posted(invoice, first)])
    assert second.decision == Decision.BLOCK
    assert {Code.DUPLICATE, Code.OVERBILLED} <= codes(second)


def test_missing_bank_account_needs_a_person(erp, pick):
    invoice = Invoice(**{**pick("clean")["fields"], "bank_account": None})
    assert codes(match(invoice, erp)) == {Code.NO_BANK}


def test_unknown_tax_id_does_not_fall_back_to_the_name(erp, pick):
    invoice = Invoice(**{**pick("clean")["fields"], "vendor_tax_id": "TX000000000"})
    assert Code.UNKNOWN_VENDOR in codes(match(invoice, erp))


def test_interval_matches_known_values():
    low, high = interval(0, 72)
    assert low == 0 and high == pytest.approx(0.0507, abs=0.001)
