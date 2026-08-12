# Finfully — Automation Engineering Intern exercise

**Time: 60–90 minutes. Stop at 90 minutes even if you are not finished.**

## The situation

Every night a job reads the day's sales export from a customer's ERP, groups
the lines into invoices, posts each invoice to their accounting system and
writes a reconciliation report. Someone wrote it in a hurry last quarter. It
worked on the demo file.

Since it went live the accounting team has raised three tickets:

1. "The job died at 2am and nothing posted."
2. "Yesterday's sales total in the accounting system is higher than the ERP's."
3. "We had to reverse two documents that were created twice."

Your job is to make the pipeline behave the way `SPEC.md` says it should.

## What you are given

```
pipeline.py         the job. This is the file you fix.
mock_api.py         stand-in for the accounting system's API. Do not edit it.
SPEC.md             the required behaviour. Read it first.
data/               a day's export and the customer master
tests/test_visible.py  a few smoke tests
SUBMISSION.md       two short questions to answer
```

Run it:

```bash
pip install -r requirements.txt
python pipeline.py --lines data/sales_lines.csv \
                   --customers data/customers.csv --run-date 2026-08-10
pytest -q
```

## The API

`mock_api.py` behaves like the real vendor sandbox. Its documented responses:

| response | meaning |
|---|---|
| `201` | document created |
| `409` | this `Idempotency-Key` was used before; the document already exists |
| `422` | permanently invalid, do not retry |
| `500` / `503` | server-side error, safe to retry |
| `ApiTimeout` | no response came back. **The write may still have landed.** |

The sandbox has a handful of invoice numbers wired to misbehave on purpose so
you can exercise your error handling; they are listed at the top of
`mock_api.py`. `state/api_journal.json` is the accounting system's database —
if a document is in there, it really exists, and creating it twice is a real
problem for a real finance team.

## What to submit

The repository with your changes, plus `SUBMISSION.md` filled in. Keep the
CLI and the report schema exactly as specified — we run your code against a
different day's export, so anything hard-coded to this dataset will fail.

## Using AI

Use whatever tools you normally use, Claude and ChatGPT included. We do not
care whether you typed the code. We do care that you can explain it: if you
move forward, the next stage is a 45-minute session where we work in your
submission together and you make a change to it live. Submitting something
you cannot walk through will waste both our time.

The visible tests are a smoke test, not the bar. Passing them does not mean
you are done; read `SPEC.md` and check your own work against it.
