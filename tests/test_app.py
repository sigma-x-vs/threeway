import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from threeway.app import create_app, parse_users
from threeway.extraction import RuleReader

CLERK, CLERK2, BOSS = "c" * 24, "d" * 24, "b" * 24
USERS = f"asha:clerk:{CLERK},mia:clerk:{CLERK2},ravi:approver:{BOSS}"


@pytest.fixture
def client(erp, tmp_path):
    return TestClient(create_app(erp, tmp_path, parse_users(USERS), RuleReader()))


@pytest.fixture
def send(client, data):
    def go(case, token=CLERK):
        content = (data / "invoices" / case["file"]).read_bytes()
        return client.post(
            "/api/invoices", files={"file": (case["file"], content, "application/pdf")}, headers=auth(token)
        )

    return go


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def decide(client, item, action, reason="", token=BOSS):
    return client.post(
        f"/api/invoices/{item['id']}/decision", json={"action": action, "reason": reason}, headers=auth(token)
    )


def test_every_api_route_needs_a_token(client):
    checked = 0
    for method, path in [
        ("get", "/api/me"),
        ("get", "/api/invoices"),
        ("post", "/api/invoices"),
        ("get", f"/api/invoices/{'0' * 32}"),
        ("get", f"/api/invoices/{'0' * 32}/pdf"),
        ("put", f"/api/invoices/{'0' * 32}/data"),
        ("post", f"/api/invoices/{'0' * 32}/decision"),
    ]:
        for headers in ({}, auth("wrong" * 6)):
            assert getattr(client, method)(path, headers=headers).status_code == 401, path
            checked += 1
    assert checked == 14


def test_clean_invoice_is_approved_by_the_rules(send, pick):
    item = send(pick("clean")).json()
    assert item["status"] == "approved" and [h["who"] for h in item["history"]] == ["asha", "matching rules"]


def test_problem_invoice_waits_and_needs_a_reason(client, send, pick):
    item = send(pick("price_rise")).json()
    assert item["status"] == "waiting"
    assert decide(client, item, "approve", "ok").status_code == 422
    assert decide(client, item, "approve", "Price rise agreed with buyer", CLERK).status_code == 403
    done = decide(client, item, "approve", "Price rise agreed with buyer")
    assert done.json()["status"] == "approved" and done.json()["history"][-1]["who"] == "ravi"
    assert decide(client, item, "reject", "too late").status_code == 409


def test_same_file_and_same_number_are_caught(client, send, pick, data):
    case = pick("clean")
    assert send(case).status_code == 201
    assert send(case).status_code == 409
    changed = (data / "invoices" / case["file"]).read_bytes() + b"\n%x"
    again = client.post("/api/invoices", files={"file": ("copy.pdf", changed)}, headers=auth(CLERK)).json()
    assert again["result"]["decision"] == "block" and "DUPLICATE" in {p["code"] for p in again["result"]["problems"]}


def test_two_people_uploading_together_create_one_invoice(send, pick):
    with ThreadPoolExecutor(6) as pool:
        codes = sorted(r.status_code for r in pool.map(lambda _: send(pick("clean")), range(6)))
    assert codes == [201, 409, 409, 409, 409, 409]


def test_unreadable_invoice_can_be_typed_in_but_not_self_approved(client, send, pick):
    case = pick("clean", "D")  # the fixed rules cannot read this layout
    item = send(case).json()
    assert item["invoice"] is None and item["result"]["problems"][0]["code"] == "UNREADABLE"
    assert decide(client, item, "approve", "I am sure it is fine").status_code == 409
    fixed = client.put(f"/api/invoices/{item['id']}/data", json=case["fields"], headers=auth(CLERK2)).json()
    assert fixed["result"]["decision"] == "approve" and fixed["status"] == "waiting"
    assert decide(client, item, "approve").json()["status"] == "approved"


def test_uploader_cannot_decide_even_with_both_roles(erp, tmp_path, data, pick):
    client = TestClient(create_app(erp, tmp_path, parse_users(f"sam:clerk:{CLERK},sam:approver:{BOSS}"), RuleReader()))
    content = (data / "invoices" / pick("price_rise")["file"]).read_bytes()
    item = client.post("/api/invoices", files={"file": ("a.pdf", content)}, headers=auth(CLERK)).json()
    assert decide(client, item, "approve", "I approve my own invoice").status_code == 403


def test_changed_records_stop_an_old_approval(client, send, pick, erp):
    case = pick("price_rise")
    item = send(case).json()
    erp.order(case["fields"]["po_number"]).currency = "JPY"
    assert decide(client, item, "approve", "Price rise agreed with buyer").status_code == 409
    fresh = client.get(f"/api/invoices/{item['id']}", headers=auth(BOSS)).json()
    assert fresh["status"] == "waiting" and "CURRENCY" in {p["code"] for p in fresh["result"]["problems"]}


@pytest.mark.parametrize(
    ("name", "content", "status"), [("a.pdf", b"not a pdf", 415), ("big.pdf", b"%PDF-" + b"0" * (5 * 1024 * 1024), 413)]
)
def test_bad_uploads_are_refused(client, name, content, status):
    assert client.post("/api/invoices", files={"file": (name, content)}, headers=auth(CLERK)).status_code == status


def test_path_in_a_filename_is_ignored(client, tmp_path):
    item = client.post(
        "/api/invoices", files={"file": ("../../evil.pdf", b"%PDF-1.4 nothing")}, headers=auth(CLERK)
    ).json()
    assert item["filename"] == "evil.pdf"
    assert [p.name for p in (tmp_path / "files").iterdir()] == [item["id"] + ".pdf"]


def test_history_cannot_be_rewritten(client, send, pick, tmp_path):
    send(pick("clean"))
    with sqlite3.connect(tmp_path / "threeway.db") as db:
        for statement in ("UPDATE history SET who = 'nobody'", "DELETE FROM history WHERE id = 1"):
            with pytest.raises(sqlite3.IntegrityError, match="append-only"):
                db.execute(statement)


def test_security_headers(client):
    page = client.get("/")
    assert page.status_code == 200 and "default-src 'self'" in page.headers["content-security-policy"]


@pytest.mark.parametrize("raw", ["", "a:clerk:short", "a:boss:" + "x" * 24, "nonsense"])
def test_weak_user_settings_are_refused(raw):
    with pytest.raises(ValueError):
        parse_users(raw)


def test_summary_counts_automatic_approvals_and_stopped_invoices(client, send, pick):
    for scenario in ("clean", "price_rise", "changed_bank"):
        send(pick(scenario))
    page = client.get("/api/invoices", headers=auth(BOSS)).json()
    assert page["counts"] == {"approved": 1, "waiting": 2}
    assert page["summary"] == {"stopped": 1, "automatic": 1}
