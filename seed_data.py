"""Synthetic demonstration data loader for repeatable offline testing.

Purpose:
- Populates SQLite with 3 fictional supplier invoices so reviewers can test
  invoice history, warnings, and duplicate detection WITHOUT spending Gemini
  API quota.
- Fully idempotent: deterministic SHA-256 hashes ensure clicking "Load Sample
  Demo History" multiple times never inserts duplicate rows.
- Every record is explicitly labeled as synthetic demonstration data.
- Never runs automatically at app startup.
"""

from __future__ import annotations

import hashlib
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Optional, Union

import db
from duplicate_checker import check_duplicates
from schemas import ExtractedInvoice, LineItem
from validator import validate_invoice

SYNTHETIC_MARKER = "[SYNTHETIC DEMO DATA]"


def _deterministic_hash(seed_key: str) -> str:
    """Return a deterministic lowercase SHA-256 digest for a synthetic record."""
    return hashlib.sha256(seed_key.encode("utf-8")).hexdigest().lower()


def _build_demo_records() -> list[dict]:
    """Define 3 completely fictional city-council supplier invoice examples."""
    clean_invoice = ExtractedInvoice(
        vendor_name="Greenfield Office Supplies Ltd",
        invoice_number="GF-2026-101",
        invoice_date=date(2026, 12, 1),
        due_date=date(2026, 12, 31),
        currency="USD",
        line_items=[
            LineItem(
                description="Recycled copy paper (case)",
                quantity=Decimal("5"),
                unit_price=Decimal("40.00"),
                line_total=Decimal("200.00"),
            ),
            LineItem(
                description="Laser printer toner cartridge",
                quantity=Decimal("2"),
                unit_price=Decimal("125.00"),
                line_total=Decimal("250.00"),
            ),
        ],
        subtotal=Decimal("450.00"),
        tax_amount=Decimal("45.00"),
        grand_total=Decimal("495.00"),
    )

    math_error_invoice = ExtractedInvoice(
        vendor_name="Riverbend Print & Copy Ltd",
        invoice_number="RB-2026-204",
        invoice_date=date(2026, 12, 5),
        due_date=date(2027, 1, 4),
        currency="USD",
        line_items=[
            LineItem(
                description="Council newsletter printing (batch)",
                quantity=Decimal("10"),
                unit_price=Decimal("20.00"),
                line_total=Decimal("200.00"),
            ),
            LineItem(
                description="Public consultation poster pack",
                quantity=Decimal("1"),
                unit_price=Decimal("150.00"),
                line_total=Decimal("150.00"),
            ),
        ],
        subtotal=Decimal("350.00"),
        tax_amount=Decimal("35.00"),
        # Deliberate +30.00 error: 350.00 + 35.00 = 385.00, stated = 415.00
        grand_total=Decimal("415.00"),
    )

    missing_info_invoice = ExtractedInvoice(
        vendor_name="Northside Maintenance Services",
        invoice_number=None,
        invoice_date=date(2026, 12, 10),
        due_date=None,
        currency="USD",
        line_items=[
            LineItem(
                description="Emergency park lighting repair",
                quantity=Decimal("1"),
                unit_price=Decimal("300.00"),
                line_total=Decimal("300.00"),
            ),
        ],
        subtotal=Decimal("300.00"),
        tax_amount=None,
        grand_total=Decimal("300.00"),
    )

    return [
        {
            "file_name": "synthetic_demo_greenfield_clean.pdf",
            "file_hash": _deterministic_hash("SMARTDOCS_SYNTHETIC_V1:GF-2026-101"),
            "page_count": 1,
            "invoice": clean_invoice,
            "human_decision": "reviewed_safe",
            "reviewer_note": (
                f"{SYNTHETIC_MARKER} Clean baseline invoice — "
                "line items, subtotal, tax, and total verified."
            ),
        },
        {
            "file_name": "synthetic_demo_riverbend_math_error.pdf",
            "file_hash": _deterministic_hash("SMARTDOCS_SYNTHETIC_V1:RB-2026-204"),
            "page_count": 1,
            "invoice": math_error_invoice,
            "human_decision": "flagged_hold",
            "reviewer_note": (
                f"{SYNTHETIC_MARKER} Held due to +30.00 grand total mismatch "
                "pending supplier correction."
            ),
        },
        {
            "file_name": "synthetic_demo_northside_missing_info.pdf",
            "file_hash": _deterministic_hash("SMARTDOCS_SYNTHETIC_V1:NORTHSIDE-MISSING"),
            "page_count": 1,
            "invoice": missing_info_invoice,
            "human_decision": "pending",
            "reviewer_note": (
                f"{SYNTHETIC_MARKER} Missing invoice number, due date, "
                "and tax statement — awaiting clerk review."
            ),
        },
    ]


def seed_sample_invoices(
    db_path: Optional[Union[Path, str]] = None,
) -> dict[str, int]:
    """Insert synthetic demo invoices idempotently into SQLite.

    Returns a summary dictionary: `{"inserted": <int>, "skipped": <int>}`.
    Existing records (including real/user-uploaded invoices) are never deleted
    or overwritten.
    """
    db.init_db(db_path=db_path)
    inserted = 0
    skipped = 0

    for item in _build_demo_records():
        if db.find_by_file_hash(item["file_hash"], db_path=db_path) is not None:
            skipped += 1
            continue

        invoice: ExtractedInvoice = item["invoice"]
        existing = db.get_all_for_duplicate_check(db_path=db_path)
        dup_matches = check_duplicates(
            invoice=invoice,
            existing_records=existing,
            file_hash=item["file_hash"],
        )
        validation_result = validate_invoice(
            invoice=invoice,
            duplicate_matches=dup_matches,
            page_count=item["page_count"],
        )

        db.insert_invoice(
            file_name=item["file_name"],
            file_hash=item["file_hash"],
            page_count=item["page_count"],
            original_ai_json=invoice,
            final_invoice=invoice,
            validation_result=validation_result,
            was_manually_edited=False,
            human_decision=item["human_decision"],
            reviewer_note=item["reviewer_note"],
            db_path=db_path,
        )
        inserted += 1

    return {"inserted": inserted, "skipped": skipped}
