import json

from threeway.agent import MAX_STEPS, TOOLS, investigate
from threeway.matching import match
from threeway.models import Invoice


def setup(erp, case):
    invoice = Invoice(**case["fields"])
    return invoice, match(invoice, erp)


NOTE = {
    "summary": "The price rose. A new price list is likely.",
    "action": "ask_supplier",
    "message": "Please confirm the price.",
}


def test_looks_things_up_then_writes_a_note(erp, pick, fake):
    case = pick("price_rise")
    invoice, result = setup(erp, case)
    model = fake([("get_order", {}), ("get_receipts", {})], [("submit_note", NOTE)])
    note = investigate(invoice, result, erp, model)
    assert note.source == "model" and note.steps == ["get_order", "get_receipts", "submit_note"]
    assert case["fields"]["po_number"] in model.seen[1]["messages"][-2]["content"]


def test_tools_take_no_record_ids_and_cannot_change_anything():
    names = {t["function"]["name"]: t["function"]["parameters"]["properties"] for t in TOOLS}
    assert all(not props for name, props in names.items() if name != "submit_note")
    assert not any(word in name for name in names for word in ("approve", "pay", "update", "delete"))


def test_never_drafts_a_message_when_bank_details_changed(erp, pick, fake):
    invoice, result = setup(erp, pick("changed_bank"))
    note = investigate(invoice, result, erp, fake([("submit_note", {**NOTE, "message": "Is your new account right?"})]))
    assert (note.action, note.message) == ("verify_bank_by_phone", "")


def test_another_suppliers_order_is_not_revealed(erp, pick, fake):
    invoice, result = setup(erp, pick("other_suppliers_order"))
    model = fake([("get_order", {}), ("get_receipts", {})], [("submit_note", NOTE)])
    investigate(invoice, result, erp, model)
    replies = [json.loads(m["content"]) for m in model.seen[1]["messages"] if m["role"] == "tool"]
    assert replies == ["No order for this supplier."] * 2


def test_falls_back_to_rules_when_the_model_fails_or_loops(erp, pick, fake):
    invoice, result = setup(erp, pick("price_rise"))
    failed = investigate(invoice, result, erp, fake(TimeoutError()))
    assert failed.source == "rules" and failed.steps == ["model failed: TimeoutError"]
    looped = investigate(invoice, result, erp, fake(*[[("get_order", {})]] * (MAX_STEPS + 5)))
    assert looped.source == "rules" and len(looped.steps) == MAX_STEPS


def test_a_note_cannot_carry_an_approval(erp, pick, fake):
    invoice, result = setup(erp, pick("price_rise"))
    note = investigate(
        invoice, result, erp, fake([("submit_note", {**NOTE, "action": "approve"})], [("submit_note", NOTE)])
    )
    assert note.action == "ask_supplier"
