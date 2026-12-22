"""Web API and review screen."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import Field

from . import llm
from .agent import investigate, rule_note
from .erp import Erp
from .extraction import ModelReader, Reader, RuleReader
from .matching import as_posted, match
from .models import Decision, Invoice, MatchResult, Strict
from .pipeline import process
from .store import Store, earlier, get, log, now

MAX_BYTES = 5 * 1024 * 1024
STATIC = Path(__file__).parent / "static"
HEADERS = {
    "Content-Security-Policy": "default-src 'self'; frame-src blob:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


@dataclass(frozen=True)
class User:
    name: str
    role: str  # clerk or approver


class Verdict(Strict):
    action: Literal["approve", "reject"]
    reason: str = Field(default="", max_length=500)


def parse_users(raw: str) -> dict[str, User]:
    """'asha:clerk:TOKEN,ravi:approver:TOKEN' becomes token -> user."""
    users = {}
    for entry in filter(None, (e.strip() for e in raw.split(","))):
        parts = entry.split(":")
        if len(parts) != 3 or parts[1] not in {"clerk", "approver"} or len(parts[2]) < 20:
            raise ValueError("THREEWAY_USERS needs name:clerk|approver:token, with tokens of 20 characters or more")
        users[parts[2]] = User(parts[0], parts[1])
    if not users:
        raise ValueError("THREEWAY_USERS is empty. Run: python -m threeway init")
    return users


bearer = HTTPBearer(auto_error=False)


def current(request: Request, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]) -> User:
    given = (credentials.credentials if credentials else "").encode()
    found = None
    for token, user in request.app.state.users.items():  # compare all, so timing says nothing
        if secrets.compare_digest(token.encode(), given):
            found = user
    if found is None:
        raise HTTPException(401, "Sign in with a valid access token.")
    return found


Signed = Annotated[User, Depends(current)]


def need(user: User, role: str) -> None:
    if user.role != role:
        raise HTTPException(403, f"Only a {role} can do this.")


def create_app(
    erp: Erp, folder: Path, users: dict[str, User], reader: Reader, model: llm.Model | None = None
) -> FastAPI:
    app = FastAPI(title="Threeway", docs_url=None, redoc_url=None, openapi_url=None)
    folder = Path(folder)
    files = folder / "files"
    files.mkdir(parents=True, exist_ok=True)
    store = Store(folder / "threeway.db")
    app.state.users = users

    @app.middleware("http")
    async def headers(request: Request, call_next):
        response = await call_next(request)
        for key, value in HEADERS.items():
            response.headers.setdefault(key, value)
        return response

    @app.get("/health")
    def health():
        return {"ok": True}

    @app.get("/api/me")
    def me(user: Signed):
        return {"name": user.name, "role": user.role, "reader": getattr(reader, "name", "custom")}

    @app.get("/api/invoices")
    def listing(user: Signed, status: Literal["waiting", "approved", "rejected"] = "waiting"):
        with store.read() as db:
            rows = db.execute(
                "SELECT id, filename, created, status, json_extract(invoice,'$.vendor_name') AS vendor, json_extract(invoice,'$.invoice_number') AS number,"
                " json_extract(invoice,'$.total') AS total, json_extract(invoice,'$.currency') AS currency, json_extract(result,'$.decision') AS decision,"
                " json_array_length(result,'$.problems') AS problems FROM invoices WHERE status = ? ORDER BY created DESC, rowid DESC LIMIT 200",
                (status,),
            )
            counts = {
                r["status"]: r["n"] for r in db.execute("SELECT status, COUNT(*) AS n FROM invoices GROUP BY status")
            }
            stopped = db.execute(
                "SELECT COUNT(*) FROM invoices WHERE status = 'waiting' AND json_extract(result,'$.decision') = 'block'"
            ).fetchone()[0]
            automatic = db.execute(
                "SELECT COUNT(*) FROM history WHERE action = 'approved' AND who = 'matching rules'"
            ).fetchone()[0]
            summary = {"stopped": stopped, "automatic": automatic}
            return {"items": [dict(r) for r in rows], "counts": counts, "summary": summary}

    @app.post("/api/invoices", status_code=201)
    def upload(user: Signed, file: Annotated[UploadFile, File()]):
        need(user, "clerk")
        data = file.file.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise HTTPException(413, "The file is larger than 5 MB.")
        if not data.startswith(b"%PDF-"):
            raise HTTPException(415, "Only PDF files are accepted.")
        digest = hashlib.sha256(data).hexdigest()
        with store.read() as db:
            if db.execute("SELECT 1 FROM invoices WHERE sha256 = ? AND status != 'rejected'", (digest,)).fetchone():
                raise HTTPException(409, "This exact file was already uploaded.")
        invoice, _ = first = process(data, reader, erp)  # slow part, done without holding the lock
        invoice_id = uuid.uuid4().hex
        note = investigate(invoice, first[1], erp, model) if invoice else rule_note(None, first[1])
        (files / f"{invoice_id}.pdf").write_bytes(data)
        with store.write() as db:
            if db.execute("SELECT 1 FROM invoices WHERE sha256 = ? AND status != 'rejected'", (digest,)).fetchone():
                raise HTTPException(409, "This exact file was already uploaded.")
            result = match(invoice, erp, earlier(db, invoice_id)) if invoice else first[1]
            if result != first[1]:
                note = rule_note(invoice, result)
            approved = result.decision == Decision.APPROVE
            _save(
                db,
                invoice_id,
                invoice,
                result,
                note,
                insert=(
                    Path(file.filename or "invoice.pdf").name[:120],
                    digest,
                    user.name,
                    "approved" if approved else "waiting",
                ),
            )
            log(db, invoice_id, user.name, "uploaded")
            if approved:
                log(db, invoice_id, "matching rules", "approved", "Every check passed.")
            return get(db, invoice_id)

    def _save(db, invoice_id, invoice, result, note, insert=None, corrected_by=None):
        posted = as_posted(invoice, result) if invoice else None
        values = (
            invoice.model_dump_json() if invoice else None,
            result.model_dump_json(),
            note.model_dump_json(),
            posted.model_dump_json() if posted else None,
        )
        if insert:
            db.execute(
                "INSERT INTO invoices(id, created, filename, sha256, uploaded_by, status, invoice, result, note, posted) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (invoice_id, now(), *insert, *values),
            )
        else:
            db.execute(
                "UPDATE invoices SET invoice=?, result=?, note=?, posted=?, corrected_by=COALESCE(?, corrected_by) WHERE id=?",
                (*values, corrected_by, invoice_id),
            )

    def _waiting(db, invoice_id: str) -> dict:
        item = get(db, invoice_id)
        if item is None:
            raise HTTPException(404, "Invoice not found.")
        if item["status"] != "waiting":
            raise HTTPException(409, f"This invoice is already {item['status']}.")
        return item

    @app.get("/api/invoices/{invoice_id}")
    def detail(user: Signed, invoice_id: uuid.UUID):
        with store.read() as db:
            item = get(db, invoice_id.hex)
        if item is None:
            raise HTTPException(404, "Invoice not found.")
        return item

    @app.get("/api/invoices/{invoice_id}/pdf")
    def pdf(user: Signed, invoice_id: uuid.UUID):
        path = files / f"{invoice_id.hex}.pdf"  # built from a validated UUID, never from the filename
        if not path.is_file():
            raise HTTPException(404, "File not found.")
        return FileResponse(path, media_type="application/pdf")

    @app.put("/api/invoices/{invoice_id}/data")
    def correct(user: Signed, invoice_id: uuid.UUID, invoice: Invoice):
        """A clerk types what the reader got wrong. It always still needs an approver."""
        need(user, "clerk")
        with store.write() as db:
            item = _waiting(db, invoice_id.hex)
            result = match(invoice, erp, earlier(db, item["id"]))
            _save(db, item["id"], invoice, result, rule_note(invoice, result), corrected_by=user.name)
            log(
                db,
                item["id"],
                user.name,
                "corrected the data",
                json.dumps(_changes(item["invoice"], invoice.model_dump(mode="json")))[:2000],
            )
            return get(db, item["id"])

    @app.post("/api/invoices/{invoice_id}/decision")
    def decide(user: Signed, invoice_id: uuid.UUID, verdict: Verdict):
        need(user, "approver")
        with store.write() as db:
            item = _waiting(db, invoice_id.hex)
            if user.name in (item["uploaded_by"], item["corrected_by"]):
                raise HTTPException(403, "Someone who uploaded or corrected an invoice cannot decide on it.")
            if verdict.action == "approve":
                if item["invoice"] is None:
                    raise HTTPException(409, "This invoice could not be read. Correct the data first.")
                invoice = Invoice(**item["invoice"])
                fresh = match(invoice, erp, earlier(db, item["id"]))
                if fresh != MatchResult(**item["result"]):
                    _save(db, item["id"], invoice, fresh, rule_note(invoice, fresh))
                    log(db, item["id"], "matching rules", "checked again", "Records changed since the last check.")
                    changed = True
                else:
                    changed = False
                if not changed and fresh.decision != Decision.APPROVE and len(verdict.reason) < 10:
                    raise HTTPException(422, "Give a reason of at least 10 characters to approve despite problems.")
            else:
                changed = False
                if len(verdict.reason) < 3:
                    raise HTTPException(422, "Give a reason for rejecting.")
            if not changed:
                status = {"approve": "approved", "reject": "rejected"}[verdict.action]
                db.execute("UPDATE invoices SET status = ? WHERE id = ?", (status, item["id"]))
                log(db, item["id"], user.name, status, verdict.reason)
            updated = get(db, item["id"])
        if changed:
            raise HTTPException(409, "Purchasing records changed. The result was updated, so please review it again.")
        return updated

    @app.get("/")
    def home() -> Response:
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


def _changes(before: dict | None, after: dict) -> dict:
    return {
        k: [None if before is None else before.get(k), v]
        for k, v in after.items()
        if before is None or before.get(k) != v
    }


def from_env() -> FastAPI:
    folder = Path(os.environ.get("THREEWAY_DATA", "data"))
    model = llm.from_env()
    return create_app(
        Erp.load(folder / "erp.json"),
        folder / "app",
        parse_users(os.environ.get("THREEWAY_USERS", "")),
        ModelReader(model) if model else RuleReader(),
        model,
    )
