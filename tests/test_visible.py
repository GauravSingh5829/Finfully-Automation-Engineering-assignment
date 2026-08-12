"""Visible smoke tests. Passing these is necessary, not sufficient.

They run pipeline.py as a subprocess, so you are free to restructure the code
however you like as long as the CLI and the report schema stay the same.
"""
import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIX = os.path.join(ROOT, "tests", "fixtures")


def run(tmp_path, run_date="2026-08-10"):
    report = tmp_path / "report.json"
    proc = subprocess.run(
        [sys.executable, os.path.join(ROOT, "pipeline.py"),
         "--lines", os.path.join(FIX, "mini_lines.csv"),
         "--customers", os.path.join(FIX, "mini_customers.csv"),
         "--run-date", run_date,
         "--ledger", str(tmp_path / "posted_ledger.json"),
         "--journal", str(tmp_path / "api_journal.json"),
         "--report", str(report)],
        cwd=ROOT, capture_output=True, text=True)
    data = json.loads(report.read_text()) if report.exists() else None
    return proc, data


def test_batch_survives_a_bad_row(tmp_path):
    proc, report = run(tmp_path)
    assert report is not None, f"no report written.\nstderr:\n{proc.stderr}"
    assert report["lines_read"] == 6
    assert report["lines_rejected"] == 1
    assert report["invoices_posted"] == 3


def test_reconciliation_identities_hold(tmp_path):
    _, r = run(tmp_path)
    assert r["lines_read"] == r["duplicate_lines_skipped"] + r["lines_valid"] + r["lines_rejected"]
    assert r["invoices_seen"] == (r["invoices_posted"] + r["invoices_failed"]
                                 + r["invoices_rejected"]
                                 + r["invoices_skipped_already_posted"])


def test_amounts_are_exact(tmp_path):
    _, r = run(tmp_path)
    assert r["amount_posted"] == "120890.00"
    assert r["duplicate_lines_skipped"] == 1


def test_rerun_does_not_post_twice(tmp_path):
    run(tmp_path)
    _, second = run(tmp_path)
    assert second["invoices_posted"] == 0
    assert second["invoices_skipped_already_posted"] == 3
    journal = json.loads((tmp_path / "api_journal.json").read_text())
    created = [d["invoice_no"] for d in journal["docs"]]
    assert len(created) == len(set(created)), f"duplicate documents created: {created}"


def test_exit_code_zero_when_nothing_failed(tmp_path):
    proc, r = run(tmp_path)
    assert r["invoices_failed"] == 0
    assert proc.returncode == 0
