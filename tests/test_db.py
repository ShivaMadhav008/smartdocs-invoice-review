"""Offline SQLite round-trip tests using pytest's `tmp_path` fixture.

Never creates or modifies the project's real `invoices.db`.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

import db
from duplicate_checker import check_duplicates
from schemas import ExtractedInvoice, LineItem
from validator import validate_invoice


def _sample_invoice(
    invoice_number: str = "GF-2026-101",
    grand_total: Decimal = Decimal("495.00"),
    tax_amount: Decimal | None = Decimal("45.00"),
) -> ExtractedInvoice:
    subtotal = Decimal("450.00")
    return ExtractedInvoice(
        vendor_name="Greenfield Office Supplies Ltd",
        invoice_number=invoice_number,
        invoice_date=date(2026, 12, 1),
        due_date=date(2026, 12, 31),
        currency="USD",
        line_items=[
            LineItem(
                description="Copy paper",
                quantity=Decimal("5"),
                unit_price=Decimal("40.00"),
                line_total=Decimal("200.00"),
            ),
            LineItem(
                description="Toner",
                quantity=Decimal("2"),
                unit_price=Decimal("125.00"),
                line_total=Decimal("250.00"),
            ),
        ],
        subtotal=subtotal,
        tax_amount=tax_amount,
        grand_total=grand_total,
    )


def test_db_round_trip_and_review_rules(tmp_path: Path) -> None:
    temp_db = tmp_path / "test_invoices.db"

    # 1. Initialize fresh temporary DB and verify empty reads work cleanly.
    db_path = db.init_db(db_path=temp_db)
    assert db_path.exists()
    assert db.list_invoices(db_path=temp_db) == []
    assert db.get_all_for_duplicate_check(db_path=temp_db) == []
    assert db.get_invoice_by_id(999, db_path=temp_db) is None
    assert db.find_by_file_hash("missinghash", db_path=temp_db) is None

    # 2. Insert a clean invoice and retrieve by ID and file hash.
    inv1 = _sample_invoice()
    res1 = validate_invoice(inv1)
    orig_ai_payload = inv1.model_dump(mode="json")

    rec1_id = db.insert_invoice(
        file_name="clean_invoice.pdf",
        file_hash="SHA256_CLEAN_001",
        original_ai_json=orig_ai_payload,
        final_invoice=inv1,
        validation_result=res1,
        page_count=1,
        db_path=temp_db,
    )
    assert isinstance(rec1_id, int) and rec1_id >= 1

    fetched = db.get_invoice_by_id(rec1_id, db_path=temp_db)
    assert fetched is not None
    assert fetched["file_name"] == "clean_invoice.pdf"
    assert fetched["file_hash"] == "sha256_clean_001"
    assert fetched["human_decision"] == "pending"
    assert fetched["was_manually_edited"] is False
    assert fetched["reviewed_at"] is None
    assert fetched["grand_total"] == "495.00"

    by_hash = db.find_by_file_hash("sha256_clean_001", db_path=temp_db)
    assert by_hash is not None
    assert by_hash["id"] == rec1_id

    # 3. Insert a second flagged invoice (missing tax) and test list/search.
    inv2 = _sample_invoice(
        invoice_number="GF-2026-102",
        grand_total=Decimal("450.00"),
        tax_amount=None,
    )
    res2 = validate_invoice(inv2)
    rec2_id = db.insert_invoice(
        file_name="missing_tax.pdf",
        file_hash="sha256_tax_002",
        original_ai_json=inv2,
        final_invoice=inv2,
        validation_result=res2,
        page_count=2,
        db_path=temp_db,
    )

    all_rows = db.list_invoices(db_path=temp_db)
    assert [row["id"] for row in all_rows] == [rec2_id, rec1_id]

    filtered = db.list_invoices(search="GF-2026-102", db_path=temp_db)
    assert len(filtered) == 1 and filtered[0]["id"] == rec2_id

    # 4. Flagged invoice MUST require a reviewer note to be marked reviewed_safe.
    with pytest.raises(ValueError, match="reviewer note"):
        db.update_invoice_review(
            invoice_id=rec2_id,
            human_decision="reviewed_safe",
            reviewer_note="   ",
            db_path=temp_db,
        )

    # 5. Update with valid note and edited invoice; confirm original_ai_json preserved.
    edited_inv2 = inv2.model_copy(update={"invoice_number": "GF-2026-102-REV"})
    updated = db.update_invoice_review(
        invoice_id=rec2_id,
        human_decision="reviewed_safe",
        reviewer_note="Confirmed zero-rated tax exemption with vendor.",
        final_invoice=edited_inv2,
        was_manually_edited=True,
        db_path=temp_db,
    )
    assert updated is not None
    assert updated["human_decision"] == "reviewed_safe"
    assert updated["was_manually_edited"] is True
    assert updated["reviewed_at"] is not None
    assert updated["invoice_number"] == "GF-2026-102-REV"
    # Original AI snapshot must remain unchanged!
    original_saved = json.loads(updated["original_ai_json"])
    assert original_saved["invoice_number"] == "GF-2026-102"

    # 6. Verify duplicate-check retrieval excludes self ID cleanly.
    candidates = db.get_all_for_duplicate_check(exclude_id=rec1_id, db_path=temp_db)
    assert [row["id"] for row in candidates] == [rec2_id]

    dup_matches = check_duplicates(
        inv1,
        db.get_all_for_duplicate_check(exclude_id=rec1_id, db_path=temp_db),
        file_hash="sha256_clean_001",
    )
    assert dup_matches == []
