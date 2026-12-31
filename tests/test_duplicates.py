"""Offline unit tests for normalization and duplicate detection."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from duplicate_checker import (
    check_duplicates,
    normalize_invoice_number,
    normalize_vendor_name,
)
from schemas import ExtractedInvoice, LineItem


def _make_invoice(
    vendor: str = "Greenfield Office Supplies Ltd",
    invoice_number: str = "INV-0042",
    invoice_date: date = date(2026, 12, 10),
    grand_total: Decimal = Decimal("495.00"),
) -> ExtractedInvoice:
    return ExtractedInvoice(
        vendor_name=vendor,
        invoice_number=invoice_number,
        invoice_date=invoice_date,
        due_date=date(2026, 12, 31),
        currency="USD",
        line_items=[
            LineItem(
                description="Paper",
                quantity=Decimal("1"),
                unit_price=grand_total,
                line_total=grand_total,
            )
        ],
        subtotal=grand_total,
        tax_amount=Decimal("0.00"),
        grand_total=grand_total,
    )


def test_normalization_helpers() -> None:
    assert normalize_vendor_name("ABC  Ltd.") == "abc"
    assert normalize_vendor_name("abc ltd") == "abc"
    assert normalize_vendor_name("ABC-LTD") == "abc"
    assert normalize_vendor_name("Smith Ltd") != normalize_vendor_name("Jones Ltd")
    assert normalize_vendor_name("Ltd") == "ltd"  # Never strips to empty

    assert normalize_invoice_number("INV-0042") == "inv0042"
    assert normalize_invoice_number("inv 0042") == "inv0042"
    assert normalize_invoice_number("INV/0042") == "inv0042"


def test_exact_sha256_file_match() -> None:
    existing = [
        {
            "id": 1,
            "file_hash": "abc123def456",
            "vendor_name": "Different Vendor",
            "vendor_name_normalized": "different vendor",
            "invoice_number": "OTHER-9",
            "invoice_number_normalized": "other9",
            "invoice_date": "2026-11-01",
            "grand_total": "100.00",
        }
    ]
    invoice = _make_invoice()

    matches = check_duplicates(invoice, existing, file_hash="ABC123DEF456")

    assert len(matches) == 1
    assert matches[0].match_type == "exact_file_hash"
    assert matches[0].risk_level == "high"
    assert matches[0].matched_record_id == 1


def test_normalized_vendor_and_invoice_number_match() -> None:
    existing = [
        {
            "id": 2,
            "file_hash": "different_hash_1",
            "vendor_name": "Greenfield Office Supplies Ltd.",
            "vendor_name_normalized": normalize_vendor_name("Greenfield Office Supplies Ltd."),
            "invoice_number": "INV-0042",
            "invoice_number_normalized": normalize_invoice_number("INV-0042"),
            "invoice_date": "2026-12-01",
            "grand_total": "495.00",
        }
    ]
    invoice = _make_invoice(
        vendor="greenfield office supplies limited",
        invoice_number="inv 0042",
    )

    matches = check_duplicates(invoice, existing, file_hash="different_hash_2")

    assert len(matches) == 1
    assert matches[0].match_type == "vendor_invoice_number"
    assert matches[0].risk_level == "high"
    assert matches[0].matched_record_id == 2


def test_different_vendor_same_invoice_number_no_false_positive() -> None:
    existing = [
        {
            "id": 3,
            "file_hash": "hash_a",
            "vendor_name": "Alpha Supplies Ltd",
            "vendor_name_normalized": normalize_vendor_name("Alpha Supplies Ltd"),
            "invoice_number": "INV-0042",
            "invoice_number_normalized": normalize_invoice_number("INV-0042"),
            "invoice_date": "2026-12-10",
            "grand_total": "495.00",
        }
    ]
    invoice = _make_invoice(vendor="Beta Logistics Ltd", invoice_number="INV-0042")

    matches = check_duplicates(invoice, existing, file_hash="hash_b")

    assert matches == []


def test_near_duplicate_same_vendor_amount_within_7_days() -> None:
    existing = [
        {
            "id": 4,
            "file_hash": "hash_orig",
            "vendor_name": "Greenfield Office Supplies Ltd",
            "vendor_name_normalized": normalize_vendor_name("Greenfield Office Supplies Ltd"),
            "invoice_number": "GF-2026-101",
            "invoice_number_normalized": normalize_invoice_number("GF-2026-101"),
            "invoice_date": "2026-12-08",
            "grand_total": "495.00",
        }
    ]
    # Different invoice number, 2 days later, amount off by 0.01 (within 0.02 tol).
    invoice = _make_invoice(
        vendor="Greenfield Office Supplies Ltd",
        invoice_number="GF-2026-102",
        invoice_date=date(2026, 12, 10),
        grand_total=Decimal("495.01"),
    )

    matches = check_duplicates(invoice, existing, file_hash="hash_new")

    assert len(matches) == 1
    assert matches[0].match_type == "near_duplicate_amount_date"
    assert matches[0].risk_level == "medium"
    assert matches[0].matched_record_id == 4


def test_same_vendor_and_amount_45_days_apart_no_match() -> None:
    existing = [
        {
            "id": 5,
            "file_hash": "hash_old",
            "vendor_name": "Greenfield Office Supplies Ltd",
            "vendor_name_normalized": normalize_vendor_name("Greenfield Office Supplies Ltd"),
            "invoice_number": "GF-2026-050",
            "invoice_number_normalized": normalize_invoice_number("GF-2026-050"),
            "invoice_date": "2026-10-26",
            "grand_total": "495.00",
        }
    ]
    invoice = _make_invoice(
        vendor="Greenfield Office Supplies Ltd",
        invoice_number="GF-2026-101",
        invoice_date=date(2026, 12, 10),
        grand_total=Decimal("495.00"),
    )

    matches = check_duplicates(invoice, existing, file_hash="hash_new")

    assert matches == []


def test_exclude_id_prevents_self_match() -> None:
    existing = [
        {
            "id": 10,
            "file_hash": "same_hash",
            "vendor_name": "Greenfield Office Supplies Ltd",
            "vendor_name_normalized": normalize_vendor_name("Greenfield Office Supplies Ltd"),
            "invoice_number": "INV-0042",
            "invoice_number_normalized": normalize_invoice_number("INV-0042"),
            "invoice_date": "2026-12-10",
            "grand_total": "495.00",
        }
    ]
    invoice = _make_invoice()

    matches = check_duplicates(
        invoice,
        existing,
        file_hash="same_hash",
        exclude_id=10,
    )

    assert matches == []


def test_multiple_conditions_emit_single_strongest_match_per_record() -> None:
    existing = [
        {
            "id": 7,
            "file_hash": "same_hash",
            "vendor_name": "Greenfield Office Supplies Ltd",
            "vendor_name_normalized": normalize_vendor_name("Greenfield Office Supplies Ltd"),
            "invoice_number": "INV-0042",
            "invoice_number_normalized": normalize_invoice_number("INV-0042"),
            "invoice_date": "2026-12-10",
            "grand_total": "495.00",
        }
    ]
    invoice = _make_invoice()

    matches = check_duplicates(invoice, existing, file_hash="same_hash")

    assert len(matches) == 1
    assert matches[0].match_type == "exact_file_hash"
    assert matches[0].risk_level == "high"
    assert "also matches normalized vendor name and invoice number" in matches[0].reason
