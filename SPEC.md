# SPEC — nightly sales posting job

This is the behaviour the job must have. Where a rule looks arbitrary, it is
still the rule: finance has already made the call and other systems depend on
it. Implement it as written rather than improving on it.

## Inputs

`sales_lines.csv` — one row per invoice line, exported nightly from the ERP.

| column | notes |
|---|---|
| `invoice_no` | source document number. Branch code is embedded in it. |
| `line_no` | line number within the invoice |
| `doc_type` | `sale` or `sales_return` |
| `invoice_date` | see date rules below |
| `branch` | branch code |
| `customer_code` | joins to `customers.csv` |
| `item_code`, `qty`, `uom`, `unit_price` | line detail |
| `discount_amount`, `taxable_value`, `gst_rate`, `gst_amount`, `line_total` | money |

`customers.csv` — customer master. Contains a row with code `UNKNOWN`.

Both are exports from a system nobody on our side controls. Assume the export
format is not going to be cleaned up for you.

## Rules

**R1 — Money.** All money is rupees with exactly two decimals. Use exact
decimal arithmetic rather than binary floating point, and round half up where
rounding is needed. Every amount in the report is a string with exactly two
decimal places.

**R2 — Amount formats.** Amounts may appear as `845.75`, `1,20,000.00`
(Indian grouping), `Rs. 12,345.00`, `(9,675.01)` and `9,675.01-` — the last
two mean negative. Anything that is not one of these is a `bad_amount`
rejection for that line.

**R3 — Dates.** Accept `DD-MM-YYYY`, `DD/MM/YYYY` and `YYYY-MM-DD`. The
slash form is always day-first. Anything else is a `bad_date` rejection. A
date later than the run date is a `future_date` rejection.

**R4 — Document type.** `doc_type` comes from the `doc_type` column and
nowhere else. Invoice numbers are not a reliable indicator of anything: this
customer issues returns under three different numbering series and adds new
ones when they open a branch.
Every line of a `sale` must have a positive `line_total`; every line of a
`sales_return` must have a negative one. A violation is a `sign_mismatch`
rejection.

**R5 — Duplicate lines.** The export sometimes overlaps with the previous
day's. If two rows share `(invoice_no, line_no)`:

* identical rows — keep one, count the rest in `duplicate_lines_skipped`;
* rows that differ in any field — reject **every** row of that pair with
  reason `conflicting_duplicate`. We do not guess which one is right.

**R6 — Customers.** Match on `customer_code` after trimming whitespace and
upper-casing. If there is no match, post the invoice against customer code
`UNKNOWN` and count it in `invoices_unknown_customer`. Never drop an invoice
because its customer is missing.

**R7 — Invoice amount.** The invoice amount is the sum of its `line_total`
values. As a check, also sum `taxable_value + gst_amount` per line: the ERP
back-solves the taxable value from a negotiated inclusive price, so the two
totals differ by a paisa or two. Tolerate a difference of up to
`0.05 × (number of lines)`. Beyond that, reject the whole invoice with reason
`total_mismatch` and do not post it.

**R8 — Partial invoices.** If any line of an invoice is rejected, the whole
invoice is rejected with reason `incomplete_invoice` and is not posted. We
never post half an invoice.

**R9 — Posting.** `POST` each invoice once, with an `Idempotency-Key` equal
to its `invoice_no`. Retry at most 3 attempts in total on a timeout or a 5xx.
`409` means the key was already used — the invoice is posted, not failed.
`422` is permanent: no retries, the invoice has failed. Exhausting the
attempts is also a failure.

**R10 — Reruns.** Running the job twice on the same input must not create a
second document in the accounting system. Maintain the ledger at
`--ledger` (default `state/posted_ledger.json`); invoices already in it are
counted in `invoices_skipped_already_posted` and not re-posted.

**R11 — Exit code.** `0` if no invoice failed to post; `1` if any did; `2` if
the job could not run at all (missing input file, for example). Rejected
invoices are a normal outcome and do not by themselves make the run fail.

## Output

Write JSON to `--report` (default `reports/report_<run_date>.json`):

```json
{
  "run_date": "2026-08-10",
  "lines_read": 0,
  "duplicate_lines_skipped": 0,
  "lines_rejected": 0,
  "lines_valid": 0,
  "invoices_seen": 0,
  "invoices_posted": 0,
  "invoices_skipped_already_posted": 0,
  "invoices_failed": 0,
  "invoices_rejected": 0,
  "invoices_unknown_customer": 0,
  "amount_posted": "0.00",
  "sales_amount_posted": "0.00",
  "returns_amount_posted": "0.00",
  "amount_rejected": "0.00",
  "rejects": [{"invoice_no": "", "line_no": "", "reason": ""}],
  "rejected_invoices": [{"invoice_no": "", "reason": ""}],
  "failures": [{"invoice_no": "", "reason": ""}]
}
```

* `lines_read` counts data rows in the file.
* `amount_rejected` is the sum of the parseable `line_total` values on
  rejected invoices.
* `returns_amount_posted` is negative; `amount_posted` is the signed total.
* Reject reasons must be exactly the strings named in the rules above.

Two identities must hold, and we check them:

```
lines_read     = duplicate_lines_skipped + lines_valid + lines_rejected
invoices_seen  = invoices_posted + invoices_skipped_already_posted
               + invoices_failed + invoices_rejected
```

## CLI

Do not change it — the grader calls exactly this:

```
python pipeline.py --lines <csv> --customers <csv> --run-date YYYY-MM-DD \
                   [--ledger PATH] [--journal PATH] [--report PATH]
```
