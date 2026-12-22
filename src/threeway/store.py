"""SQLite storage: invoices waiting for or having a decision, and a log of who did what."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from .models import PostedInvoice

TABLES = """
CREATE TABLE IF NOT EXISTS invoices (
  id TEXT PRIMARY KEY, filename TEXT NOT NULL, sha256 TEXT NOT NULL, created TEXT NOT NULL,
  uploaded_by TEXT NOT NULL, corrected_by TEXT, status TEXT NOT NULL,
  invoice TEXT, result TEXT NOT NULL, note TEXT, posted TEXT);
CREATE INDEX IF NOT EXISTS invoices_status ON invoices(status, created);
CREATE INDEX IF NOT EXISTS invoices_sha ON invoices(sha256);
CREATE TABLE IF NOT EXISTS history (
  id INTEGER PRIMARY KEY, invoice_id TEXT NOT NULL REFERENCES invoices(id), at TEXT NOT NULL,
  who TEXT NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS history_invoice ON history(invoice_id);
CREATE TRIGGER IF NOT EXISTS history_no_update BEFORE UPDATE ON history BEGIN SELECT RAISE(ABORT, 'history is append-only'); END;
CREATE TRIGGER IF NOT EXISTS history_no_delete BEFORE DELETE ON history BEGIN SELECT RAISE(ABORT, 'history is append-only'); END;
"""


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.write() as db:
            for statement in TABLES.split(";\n"):
                if statement.strip():
                    db.execute(statement)

    @contextmanager
    def _open(self, begin: str) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            db.execute(begin)
            yield db
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
        finally:
            db.close()

    def read(self):
        return self._open("BEGIN")

    def write(self):
        """Takes the write lock at once, so two people cannot decide on stale data."""
        return self._open("BEGIN IMMEDIATE")


def log(db: sqlite3.Connection, invoice_id: str, who: str, action: str, detail: str = "") -> None:
    db.execute(
        "INSERT INTO history(invoice_id, at, who, action, detail) VALUES (?,?,?,?,?)",
        (invoice_id, now(), who, action, detail),
    )


def earlier(db: sqlite3.Connection, except_id: str) -> list[PostedInvoice]:
    """Every invoice not rejected counts, including ones still waiting. Two copies cannot both pass."""
    rows = db.execute(
        "SELECT posted FROM invoices WHERE status != 'rejected' AND posted IS NOT NULL AND id != ?", (except_id,)
    )
    return [PostedInvoice(**json.loads(r["posted"])) for r in rows]


def get(db: sqlite3.Connection, invoice_id: str) -> dict | None:
    row = db.execute(
        "SELECT id, filename, sha256, created, uploaded_by, corrected_by, status, invoice, result, note FROM invoices WHERE id = ?",
        (invoice_id,),
    ).fetchone()
    if row is None:
        return None
    item = dict(row)
    for key in ("invoice", "result", "note"):
        item[key] = json.loads(item[key]) if item[key] else None
    item["history"] = [
        dict(r)
        for r in db.execute(
            "SELECT at, who, action, detail FROM history WHERE invoice_id = ? ORDER BY id", (invoice_id,)
        )
    ]
    return item
