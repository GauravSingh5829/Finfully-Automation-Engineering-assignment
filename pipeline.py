"""Nightly sales posting job.

Reads the day's ERP line export, groups it into invoices, posts each invoice
to the accounting system and writes a reconciliation report.
"""
import argparse
import csv
import json
import os
import re
import sys
from collections import defaultdict
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation

from mock_api import AccountingAPI, ApiTimeout

TWOPLACES = Decimal('0.01')


def parse_amount(raw):
    """Parse monetary amount into exact Decimal rounded half-up to 2 decimals.
    
    Supports:
    - Standard: 845.75
    - Indian grouping / commas: 1,20,000.00
    - Currency prefix: Rs. 12,345.00
    - Negative forms: (9,675.01) and 9,675.01-
    Raises ValueError("bad_amount") if invalid.
    """
    if raw is None:
        raise ValueError("bad_amount")
    s = raw.strip()
    if not s:
        raise ValueError("bad_amount")

    is_neg = False
    if s.startswith("(") and s.endswith(")"):
        is_neg = True
        s = s[1:-1].strip()
    elif s.endswith("-"):
        is_neg = True
        s = s[:-1].strip()

    # Remove Rs. or Rs prefix (case insensitive)
    s = re.sub(r'^(?i:rs\.?)\s*', '', s)
    s = s.replace(",", "").strip()

    try:
        val = Decimal(s)
    except (InvalidOperation, TypeError):
        raise ValueError("bad_amount")

    if is_neg:
        val = -abs(val)

    return val.quantize(TWOPLACES, rounding=ROUND_HALF_UP)


def parse_date(raw, run_date):
    """Parse invoice date and validate against run_date.
    
    Supports:
    - DD-MM-YYYY
    - DD/MM/YYYY (day-first)
    - YYYY-MM-DD
    Raises ValueError("bad_date") if format invalid.
    Raises ValueError("future_date") if dt > run_date.
    """
    if raw is None:
        raise ValueError("bad_date")
    s = raw.strip()
    dt = None
    for fmt in ("%d-%m-%Y", "%d/%m/%Y", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(s, fmt).date()
            break
        except ValueError:
            continue

    if dt is None:
        raise ValueError("bad_date")

    if dt > run_date:
        raise ValueError("future_date")

    return dt


def load_customers(path):
    customers = {}
    if os.path.exists(path):
        with open(path, newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                code = row.get("customer_code", "").strip().upper()
                if code:
                    customers[code] = row
    return customers


def load_lines(path):
    if not os.path.exists(path):
        raise FileNotFoundError(f"Input file not found: {path}")
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def load_ledger(path):
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    return set(data)
                elif isinstance(data, dict):
                    return set(data.get("posted", []))
        except Exception:
            return set()
    return set()


def save_ledger(path, posted_set):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(sorted(list(posted_set)), f, indent=2)


def process_lines(rows, customers, run_date, posted_ledger):
    lines_read = len(rows)
    duplicate_lines_skipped = 0
    rejects = []  # list of {"invoice_no": ..., "line_no": ..., "reason": ...}
    
    # 1. Group rows by (invoice_no, line_no) to handle duplicates
    grouped_rows = defaultdict(list)
    for row in rows:
        key = (row.get("invoice_no", "").strip(), row.get("line_no", "").strip())
        grouped_rows[key].append(row)

    # De-duplicate rows
    deduped_rows = []
    for key, group in grouped_rows.items():
        if len(group) == 1:
            deduped_rows.append(group[0])
        else:
            # Check if all rows in group are identical across all keys
            first = group[0]
            is_identical = all(r == first for r in group[1:])
            if is_identical:
                duplicate_lines_skipped += (len(group) - 1)
                deduped_rows.append(first)
            else:
                # Conflicting duplicate: reject every row in this group
                inv_no, line_no = key
                for r in group:
                    rejects.append({
                        "invoice_no": inv_no,
                        "line_no": line_no,
                        "reason": "conflicting_duplicate"
                    })

    # Group valid/kept rows by invoice_no for invoice-level validation
    invoice_rows_map = defaultdict(list)
    invoice_line_errors = defaultdict(list)
    lines_valid_count = 0

    for row in deduped_rows:
        inv_no = row.get("invoice_no", "").strip()
        line_no = row.get("line_no", "").strip()
        line_error = None
        parsed_fields = {}

        # Validate Date
        try:
            inv_date = parse_date(row.get("invoice_date", ""), run_date)
            parsed_fields["date"] = inv_date
        except ValueError as e:
            line_error = str(e)

        # Validate Money Fields if date check passed
        if not line_error:
            money_cols = ["unit_price", "discount_amount", "taxable_value", "gst_amount", "line_total"]
            for col in money_cols:
                try:
                    parsed_fields[col] = parse_amount(row.get(col, ""))
                except ValueError:
                    line_error = "bad_amount"
                    break

        # Validate Doc Type & Line Total Sign
        if not line_error:
            doc_type = row.get("doc_type", "").strip()
            line_total = parsed_fields["line_total"]
            if doc_type == "sale":
                if line_total <= Decimal("0.00"):
                    line_error = "sign_mismatch"
            elif doc_type == "sales_return":
                if line_total >= Decimal("0.00"):
                    line_error = "sign_mismatch"
            else:
                line_error = "sign_mismatch"
            parsed_fields["doc_type"] = doc_type

        if line_error:
            rejects.append({
                "invoice_no": inv_no,
                "line_no": line_no,
                "reason": line_error
            })
            invoice_line_errors[inv_no].append(line_error)
        else:
            lines_valid_count += 1
            invoice_rows_map[inv_no].append((row, parsed_fields))

    lines_rejected_count = len(rejects)

    # Collect all invoice numbers seen
    all_invoice_nos = sorted(list(set(row.get("invoice_no", "").strip() for row in rows)))

    invoices_to_post = []
    rejected_invoices = []
    invoices_skipped_already_posted = 0
    invoices_unknown_customer = 0
    amount_rejected = Decimal("0.00")

    for inv_no in all_invoice_nos:
        # Check if already posted
        if inv_no in posted_ledger:
            invoices_skipped_already_posted += 1
            continue

        # Check if any line in this invoice failed
        if inv_no in invoice_line_errors or inv_no not in invoice_rows_map:
            rejected_invoices.append({
                "invoice_no": inv_no,
                "reason": "incomplete_invoice"
            })
            # Calculate parseable line_total amount for rejected invoice
            for row in rows:
                if row.get("invoice_no", "").strip() == inv_no:
                    try:
                        lt = parse_amount(row.get("line_total", ""))
                        amount_rejected += lt
                    except ValueError:
                        pass
            continue

        lines_info = invoice_rows_map[inv_no]
        # Verify invoice total vs (taxable_value + gst_amount) (Rule R7)
        sum_line_total = sum(pf["line_total"] for _, pf in lines_info)
        sum_tax_plus_gst = sum(pf["taxable_value"] + pf["gst_amount"] for _, pf in lines_info)

        diff = abs(sum_line_total - sum_tax_plus_gst)
        tolerance = Decimal("0.05") * Decimal(len(lines_info))

        if diff > tolerance:
            rejected_invoices.append({
                "invoice_no": inv_no,
                "reason": "total_mismatch"
            })
            amount_rejected += sum_line_total
            continue

        # Customer matching (Rule R6)
        raw_cust = lines_info[0][0].get("customer_code", "").strip().upper()
        cust_code = raw_cust
        if cust_code not in customers and cust_code != "UNKNOWN":
            cust_code = "UNKNOWN"
            invoices_unknown_customer += 1

        doc_type = lines_info[0][1]["doc_type"]
        inv_date = lines_info[0][1]["date"]

        invoices_to_post.append({
            "invoice_no": inv_no,
            "invoice_date": inv_date,
            "customer_code": cust_code,
            "doc_type": doc_type,
            "amount": sum_line_total,
            "lines": lines_info
        })

    return {
        "lines_read": lines_read,
        "duplicate_lines_skipped": duplicate_lines_skipped,
        "lines_rejected": lines_rejected_count,
        "lines_valid": lines_valid_count,
        "rejects": rejects,
        "rejected_invoices": rejected_invoices,
        "invoices_to_post": invoices_to_post,
        "invoices_skipped_already_posted": invoices_skipped_already_posted,
        "invoices_unknown_customer": invoices_unknown_customer,
        "amount_rejected": amount_rejected,
        "all_invoices_count": len(all_invoice_nos)
    }


def post_invoices(api, invoices_to_post, posted_ledger, ledger_path):
    posted = []
    failures = []
    sales_amount = Decimal("0.00")
    returns_amount = Decimal("0.00")

    for inv in invoices_to_post:
        inv_no = inv["invoice_no"]
        payload = {
            "invoice_no": inv_no,
            "invoice_date": inv["invoice_date"].isoformat(),
            "customer_code": inv["customer_code"],
            "doc_type": inv["doc_type"],
            "amount": f"{inv['amount']:.2f}",
        }

        posted_success = False
        fail_reason = "api_error"

        # Retry up to 3 total attempts
        for attempt in range(3):
            try:
                resp = api.post_invoice(payload, idempotency_key=inv_no)
                if resp.status_code in (201, 409):
                    posted_success = True
                    break
                elif resp.status_code == 422:
                    fail_reason = resp.json().get("error", "validation_422")
                    break
                elif resp.status_code in (500, 503):
                    fail_reason = resp.json().get("error", "server_error")
                    # retry if attempts left
                    continue
                else:
                    fail_reason = f"http_{resp.status_code}"
                    break
            except ApiTimeout:
                fail_reason = "timeout"
                continue

        if posted_success:
            posted.append(inv)
            posted_ledger.add(inv_no)
            save_ledger(ledger_path, posted_ledger)
            if inv["doc_type"] == "sale":
                sales_amount += inv["amount"]
            else:
                returns_amount += inv["amount"]
        else:
            failures.append({
                "invoice_no": inv_no,
                "reason": fail_reason
            })

    return posted, failures, sales_amount, returns_amount


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--lines", default="data/sales_lines.csv")
    ap.add_argument("--customers", default="data/customers.csv")
    ap.add_argument("--run-date", required=True)
    ap.add_argument("--ledger", default="state/posted_ledger.json")
    ap.add_argument("--journal", default="state/api_journal.json")
    ap.add_argument("--report", default=None)
    args = ap.parse_args()

    try:
        run_date = datetime.strptime(args.run_date, "%Y-%m-%d").date()
    except ValueError:
        sys.stderr.write("Invalid run-date format. Expected YYYY-MM-DD\n")
        return 2

    try:
        customers = load_customers(args.customers)
        rows = load_lines(args.lines)
    except FileNotFoundError as e:
        sys.stderr.write(f"File error: {e}\n")
        return 2

    posted_ledger = load_ledger(args.ledger)

    processed = process_lines(rows, customers, run_date, posted_ledger)

    api = AccountingAPI(args.journal)
    posted, failures, sales_amount, returns_amount = post_invoices(
        api, processed["invoices_to_post"], posted_ledger, args.ledger
    )

    amount_posted = sales_amount + returns_amount

    report = {
        "run_date": args.run_date,
        "lines_read": processed["lines_read"],
        "duplicate_lines_skipped": processed["duplicate_lines_skipped"],
        "lines_rejected": processed["lines_rejected"],
        "lines_valid": processed["lines_valid"],
        "invoices_seen": processed["all_invoices_count"],
        "invoices_posted": len(posted),
        "invoices_skipped_already_posted": processed["invoices_skipped_already_posted"],
        "invoices_failed": len(failures),
        "invoices_rejected": len(processed["rejected_invoices"]),
        "invoices_unknown_customer": processed["invoices_unknown_customer"],
        "amount_posted": f"{amount_posted:.2f}",
        "sales_amount_posted": f"{sales_amount:.2f}",
        "returns_amount_posted": f"{returns_amount:.2f}",
        "amount_rejected": f"{processed['amount_rejected']:.2f}",
        "rejects": processed["rejects"],
        "rejected_invoices": processed["rejected_invoices"],
        "failures": failures,
    }

    report_path = args.report or f"reports/report_{args.run_date}.json"
    os.makedirs(os.path.dirname(report_path) or ".", exist_ok=True)
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, sort_keys=True)

    print(f"posted {len(posted)} invoices")

    if len(failures) > 0:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
