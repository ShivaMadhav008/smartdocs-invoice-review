"""Offline unit tests for synthetic demo seeding (`seed_data.py`)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import config
import db
import seed_data
from schemas import ExtractedInvoice, LineItem
from validator import validate_invoice


def test_seed_empty_temp_db_inserts_expected_synthetic_records(tmp_path: Path) -> None:
    temp_db = tmp_path / "seed_test.db"

    summary = seed_data.seed_sample_invoices(db_path=temp_db)

    assert summary == {"inserted": 3, "skipped": 0}
    records = db.list_invoices(db_path=temp_db)
    assert len(records) == 3

    by_file = {rec["file_name"]: rec for rec in records}

    clean = by_file["synthetic_demo_greenfield_clean.pdf"]
    assert clean["vendor_name"] == "Greenfield Office Supplies Ltd"
    assert clean["invoice_number"] == "GF-2026-101"
    assert clean["triage_status"] == config.TRIAGE_SAFE_LABEL
    assert clean["human_decision"] == "reviewed_safe"

    math_err = by_file["synthetic_demo_riverbend_math_error.pdf"]
    assert math_err["triage_status"] == config.TRIAGE_REVIEW_LABEL
    assert math_err["human_decision"] == "flagged_hold"

    missing = by_file["synthetic_demo_northside_missing_info.pdf"]
    assert missing["triage_status"] == config.TRIAGE_REVIEW_LABEL
    assert missing["human_decision"] == "pending"


def test_seed_is_idempotent_when_called_twice(tmp_path: Path) -> None:
    temp_db = tmp_path / "seed_idempotent.db"

    first = seed_data.seed_sample_invoices(db_path=temp_db)
    second = seed_data.seed_sample_invoices(db_path=temp_db)

    assert first == {"inserted": 3, "skipped": 0}
    assert second == {"inserted": 0, "skipped": 3}
    assert len(db.list_invoices(db_path=temp_db)) == 3


def test_all_seeded_records_marked_as_synthetic(tmp_path: Path) -> None:
    temp_db = tmp_path / "seed_labels.db"
    seed_data.seed_sample_invoices(db_path=temp_db)

    for rec in db.list_invoices(db_path=temp_db):
        assert rec["file_name"].startswith("synthetic_demo_")
        assert seed_data.SYNTHETIC_MARKER in (rec["reviewer_note"] or "")


def test_seed_preserves_existing_invoice_history(tmp_path: Path) -> None:
    temp_db = tmp_path / "seed_preserve.db"

    existing_invoice = ExtractedInvoice(
        vendor_name="Harbor Electrical Co",
        invoice_number="HE-2026-009",
        invoice_date=date(2026, 11, 15),
        due_date=date(2026, 12, 15),
        currency="USD",
        line_items=[
            LineItem(
                description="Switchboard inspection",
                quantity=Decimal("1"),
                unit_price=Decimal("180.00"),
                line_total=Decimal("180.00"),
            )
        ],
        subtotal=Decimal("180.00"),
        tax_amount=Decimal("18.00"),
        grand_total=Decimal("198.00"),
    )
    existing_res = validate_invoice(existing_invoice)
    existing_id = db.insert_invoice(
        file_name="existing_invoice.pdf",
        file_hash="custom_existing_hash_001",
        original_ai_json=existing_invoice,
        final_invoice=existing_invoice,
        validation_result=existing_res,
        human_decision="pending",
        db_path=temp_db,
    )

    summary = seed_data.seed_sample_invoices(db_path=temp_db)
    assert summary == {"inserted": 3, "skipped": 0}

    records = db.list_invoices(db_path=temp_db)
    assert len(records) == 4
    preserved = db.get_invoice_by_id(existing_id, db_path=temp_db)
    assert preserved is not None
    assert preserved["file_name"] == "existing_invoice.pdf"
    assert preserved["vendor_name"] == "Harbor Electrical Co"
