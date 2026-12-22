import json
from decimal import Decimal

import pytest

from threeway.extraction import ExtractionError, ModelReader, extract, parse_number, pdf_text
from threeway.models import Invoice


def pdf(data, case):
    return (data / "invoices" / case["file"]).read_bytes()


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        ("1,234.50", "1234.50"),
        ("1.234,50", "1234.50"),
        ("1.864", "1864"),
        ("12", "12"),
        ("0,42", "0.42"),
        ("1,234,567.8", "1234567.8"),
        ("€12.05", "12.05"),
    ],
)
def test_numbers_in_both_styles(raw, want):
    assert parse_number(raw) == Decimal(want)


@pytest.mark.parametrize("junk", [b"", b"%PDF-1.4 broken", b"hello"])
def test_unreadable_files_raise_a_clear_error(junk):
    with pytest.raises(ExtractionError):
        pdf_text(junk)


@pytest.mark.parametrize("layout", "DEF")
def test_model_reader_accepts_a_correct_reading_of_unseen_layouts(data, pick, fake, layout):
    case = pick("clean", layout)
    invoice = extract(pdf(data, case), ModelReader(fake(json.dumps({**case["fields"], "invoice_date": None}))))
    assert invoice == Invoice(**case["fields"])


def test_model_gets_one_chance_to_fix_an_invented_value(data, pick, fake):
    case = pick("clean", "D")
    wrong = {**case["fields"], "total": "1.23"}
    model = fake(json.dumps(wrong), json.dumps(case["fields"]))
    assert extract(pdf(data, case), ModelReader(model)).total == Decimal(case["fields"]["total"])
    assert "total" in model.seen[1]["messages"][-1]["content"]
    with pytest.raises(ExtractionError, match="total"):
        extract(pdf(data, case), ModelReader(fake(json.dumps(wrong), json.dumps(wrong))))


@pytest.mark.parametrize("reply", ["not json", "[]", "{}", '{"total": "NaN"}'])
def test_bad_model_replies_are_rejected(data, pick, fake, reply):
    with pytest.raises(ExtractionError):
        extract(pdf(data, pick("clean")), ModelReader(fake(reply, reply)))
