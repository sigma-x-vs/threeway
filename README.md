# Threeway

[![Tests](https://github.com/sigma-x-vs/threeway/actions/workflows/test.yml/badge.svg)](https://github.com/sigma-x-vs/threeway/actions/workflows/test.yml)

Threeway reads a supplier invoice and compares it with the purchase order and the goods received. It approves the invoice only when everything agrees. Otherwise it explains the problem and gives it to a person.

**The main idea: AI may read the invoice, but it never decides about money.** Fixed rules decide, and every value the reader returns must be printed on the invoice.

![The approver's screen: 330 lamps were billed but only 320 arrived, shown beside the original invoice](docs/screen.jpg)

## Results

I took 192 correct readings and broke each one in up to nine ways, such as skipping a line or inventing an order number. That made 1,580 bad readings.

| Protection | Bad readings approved | Of those, invoices that should have been stopped |
|---|---|---|
| Matching rules alone | 66 of 1,580 | 48 |
| Rules, plus every value must be printed on the invoice | **0 of 1,580** | **0** |

The most dangerous mistake is a reader that "helpfully" reports the ordered price instead of the higher price on the invoice. Everything then adds up, so rules alone approve it. This test also exposed a real gap: when the bank account was missed, 12 invoices with changed bank details got through. A missing bank account now always goes to a person. Because that fix came from this same test, the zero is not independent proof.

Reading and matching on 192 sample invoices:

| Reader | Layouts | Fields correct | Right decision (95% CI) | Wrongly approved |
|---|---|---|---|---|
| None: correct fields supplied, to test the rules | All six | n/a | 192 of 192 (98-100%) | 0 of 144 |
| Fixed patterns, no AI | Three it was written for | 100% | 96 of 96 (96-100%) | 0 of 72 |
| Fixed patterns, no AI | Three it has never seen | 0% | 54 of 96 (46-66%) | 0 of 72 |
| AI model | Three it has never seen | **Not measured yet** | | |

Fixed patterns cannot read any new layout, so those invoices all go to a person. That is safe but not useful, and it is why the AI reader exists. Its code is tested with prepared replies, but I have not yet measured it with a real model. To do that, set a model in `.env` and run:

```
python -m threeway evaluate --reader model --split test
```

Full numbers are in [`reports/`](reports).

## How it works

```mermaid
flowchart LR
  P[Invoice PDF] --> R[Reader: AI model or fixed patterns]
  R --> G{Is every value printed on the invoice?}
  G -- no --> H[A person types in the data]
  G -- yes --> M[Matching rules]
  E[(Orders, receipts, suppliers, earlier invoices)] --> M
  H --> M
  M -- every check passes --> A[Approved]
  M -- any problem --> I[Investigator explains and drafts a message]
  I --> D[An approver decides and gives a reason]
```

| File | What it does |
|---|---|
| `extraction.py` | Reads PDFs, and rejects values that are not printed on them |
| `matching.py` | The checks and limits, with no AI |
| `agent.py` | The investigator: looks up records and explains a problem |
| `app.py`, `store.py` | Sign-in, review screen, decisions and history |
| `dataset.py` | Makes the sample invoices and their correct answers |
| `evaluate.py`, `faults.py` | The two measurements above |

It checks for duplicates, changed or missing bank accounts, orders that belong to another supplier, missing orders, unknown items, price rises, billing more than was received, billing the same goods twice, wrong tax, wrong currency and wrong sums.

## Run it

You need Python 3.12 or later.

```
pip install -e . --group dev
python -m threeway init      # makes .env with two sample users
python -m threeway data      # makes 192 sample invoices
python -m threeway serve     # open http://127.0.0.1:8000
```

Sign in with a token from `.env` and add a few PDFs from `data/invoices`. Without an AI model, it reads the three known layouts.

To use a model, set `LLM_MODEL` and `LLM_API_KEY` in `.env`. For Azure OpenAI or a local server, set `LLM_BASE_URL` too. Invoice text is then sent to that provider.

With Docker, after the `init` and `data` steps:

```
docker build -t threeway .
docker run --user "$(id -u):$(id -g)" --env-file .env -p 8000:8000 -v "$PWD/data:/data" threeway
```

Run the checks with `pytest` and `ruff check .`

## Decisions worth explaining

- **Rules decide, not the model.** The same invoice always gets the same answer, and an auditor can follow it.
- **The investigator's lookup tools take no IDs.** The code already knows which invoice is open, so the model cannot mistype an order number or open another supplier's records. It has no tool that changes anything.
- **Changed bank details never produce a draft email.** The advice is always to phone the number already on file.
- **Earlier invoices count while still waiting.** Two copies uploaded together cannot both pass.
- **Everything is checked again at approval.** If records changed since the first check, the approver sees the new result first.
- **Nobody approves their own work.** The person who uploaded or corrected an invoice cannot decide on it.
- **History can only be added to.** The database refuses edits and deletions.

## Limitations

- All invoices, suppliers and orders are invented. Real invoices are messier, so expect lower results.
- I wrote both the rules and the sample cases, so 192 of 192 shows they agree, not that the rules cover real life.
- The printed-value check proves that a value appears somewhere on the invoice, not that it is in the right place.
- A changed bank account is flagged, but if a reader returns the old account when both are printed, it would be missed.
- Scanned invoices need text recognition first. They currently go to a person.
- Purchasing records come from a file. A real system needs a connector in place of `erp.py`.
- Access tokens and SQLite suit a demonstration or a small team, not a large company.
- `reportlab`, used only to make sample PDFs, installs Pillow. Pillow 13.0.0 has an open advisory without a fix (CVE-2026-137940) in a function this project does not use. The app itself does not install it.

## License

MIT
