"""Offline unit tests for deterministic invoice validation (`validator.py`)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from pydantic import ValidationError

import config
from schemas import ExtractedInvoice, ExtractedInvoiceRaw, LineItem, RawLineItem
from validator import convert_raw_invoice, validate_invoice, validate_raw_invoice


def _make_clean_invoice() -> ExtractedInvoice:
    """Return a clean baseline invoice with zero errors or warnings."""
    return ExtractedInvoice(
        vendor_name="Greenfield Office Supplies Ltd",
        invoice_number="GF-2026-101",
        invoice_date=date(2026, 12, 1),
        due_date=date(2026, 12, 31),
        currency="USD",
        line_items=[
            LineItem(
                description="Copy paper (box)",
                quantity=Decimal("5"),
                unit_price=Decimal("40.00"),
                line_total=Decimal("200.00"),
            ),
            LineItem(
                description="Laser toner cartridge",
                quantity=Decimal("2"),
                unit_price=Decimal("125.00"),
                line_total=Decimal("250.00"),
            ),
        ],
        subtotal=Decimal("450.00"),
        tax_amount=Decimal("45.00"),
        grand_total=Decimal("495.00"),
    )


def test_clean_baseline_invoice_appears_safe() -> None:
    invoice = _make_clean_invoice()
    result = validate_invoice(invoice)

    assert result.triage_status == config.TRIAGE_SAFE_LABEL
    assert result.errors == []
    assert result.warnings == []
    assert result.duplicate_matches == []
    assert result.requires_override_note is False
    assert result.computed_line_totals_sum == Decimal("450.00")
    assert result.computed_grand_total == Decimal("495.00")


def test_rounding_tolerance_0_01_passes() -> None:
    invoice = _make_clean_invoice()
    invoice.grand_total = Decimal("495.01")

    result = validate_invoice(invoice)

    assert result.triage_status == config.TRIAGE_SAFE_LABEL
    assert result.errors == []


def test_rounding_tolerance_0_05_fails() -> None:
    invoice = _make_clean_invoice()
    invoice.grand_total = Decimal("495.05")

    result = validate_invoice(invoice)

    assert result.triage_status == config.TRIAGE_REVIEW_LABEL
    assert result.requires_override_note is True
    assert any(
        "Grand total mismatch" in err
        and "expected 495.00" in err
        and "stated 495.05" in err
        and "difference 0.05" in err
        for err in result.errors
    )


def test_grand_total_error_plus_30() -> None:
    invoice = _make_clean_invoice()
    invoice.grand_total = Decimal("525.00")

    result = validate_invoice(invoice)

    assert result.triage_status == config.TRIAGE_REVIEW_LABEL
    assert any(
        "Grand total mismatch: expected 495.00, stated 525.00, difference 30.00." in err
        for err in result.errors
    )


def test_line_item_mismatch_caught_even_if_grand_total_matches() -> None:
    invoice = _make_clean_invoice()
    # 5 * 40.00 should be 200.00, but line_total says 210.00.
    # Second line total is lowered by 10.00 so subtotal/grand total still match.
    invoice.line_items[0].line_total = Decimal("210.00")
    invoice.line_items[1].unit_price = Decimal("120.00")
    invoice.line_items[1].line_total = Decimal("240.00")

    result = validate_invoice(invoice)

    assert result.triage_status == config.TRIAGE_REVIEW_LABEL
    assert any(
        "Line item 1" in err
        and "expected 200.00" in err
        and "stated 210.00" in err
        and "difference 10.00" in err
        for err in result.errors
    )


def test_missing_invoice_number_requires_review() -> None:
    invoice = _make_clean_invoice()
    invoice.invoice_number = None

    result = validate_invoice(invoice)

    assert result.triage_status == config.TRIAGE_REVIEW_LABEL
    assert result.requires_override_note is True
    assert any("invoice_number" in err for err in result.errors)


def test_missing_due_date_requires_review() -> None:
    invoice = _make_clean_invoice()
    invoice.due_date = None

    result = validate_invoice(invoice)

    assert result.triage_status == config.TRIAGE_REVIEW_LABEL
    assert result.requires_override_note is True
    assert any("due_date" in warn for warn in result.warnings)


def test_missing_tax_amount_requires_review_even_when_totals_equal() -> None:
    invoice = _make_clean_invoice()
    invoice.tax_amount = None
    invoice.subtotal = Decimal("450.00")
    invoice.grand_total = Decimal("450.00")

    result = validate_invoice(invoice)

    assert result.triage_status == config.TRIAGE_REVIEW_LABEL
    assert result.requires_override_note is True
    assert config.MISSING_TAX_MESSAGE in result.warnings
    assert result.errors == []


def test_due_date_earlier_than_invoice_date_flagged() -> None:
    invoice = _make_clean_invoice()
    invoice.invoice_date = date(2026, 12, 15)
    invoice.due_date = date(2026, 12, 10)

    result = validate_invoice(invoice)

    assert result.triage_status == config.TRIAGE_REVIEW_LABEL
    assert any("Date order error" in err for err in result.errors)


def test_negative_financial_values_and_quantities_flagged() -> None:
    invoice = _make_clean_invoice()
    invoice.line_items[0].quantity = Decimal("-2")
    invoice.subtotal = Decimal("-10.00")
    invoice.tax_amount = Decimal("-1.00")
    invoice.grand_total = Decimal("-11.00")

    result = validate_invoice(invoice)

    assert result.triage_status == config.TRIAGE_REVIEW_LABEL
    assert any("negative quantity" in err for err in result.errors)
    assert any("Negative subtotal" in err for err in result.errors)
    assert any("Negative tax_amount" in err for err in result.errors)
    assert any("Negative grand_total" in err for err in result.errors)


def test_empty_line_items_flagged() -> None:
    invoice = _make_clean_invoice()
    invoice.line_items = []

    result = validate_invoice(invoice)

    assert result.triage_status == config.TRIAGE_REVIEW_LABEL
    assert any("at least one line item" in err for err in result.errors)


def test_malformed_date_string_flagged_without_crashing() -> None:
    raw = ExtractedInvoiceRaw(
        vendor_name="Greenfield Office Supplies Ltd",
        invoice_number="GF-2026-102",
        invoice_date="01/02/2026",  # Ambiguous non-ISO date format
        due_date="2026-13-40",  # Impossible calendar date
        currency="USD",
        line_items=[
            RawLineItem(
                description="Stationery",
                quantity=1.0,
                unit_price=100.0,
                line_total=100.0,
            )
        ],
        subtotal=100.0,
        tax_amount=10.0,
        grand_total=110.0,
    )

    invoice, result = validate_raw_invoice(raw)

    assert invoice.invoice_date is None
    assert invoice.due_date is None
    assert result.triage_status == config.TRIAGE_REVIEW_LABEL
    assert any("Invalid invoice_date" in err for err in result.errors)
    assert any("Invalid due_date" in err for err in result.errors)


def test_nan_and_infinity_rejected_in_raw_conversion_and_schema() -> None:
    # 1. Direct schema construction rejects non-finite Decimals/floats.
    with pytest.raises(ValidationError):
        LineItem(description="Bad", unit_price=float("nan"))
    with pytest.raises(ValidationError):
        ExtractedInvoice(grand_total=float("inf"))
    with pytest.raises(ValidationError):
        ExtractedInvoice(subtotal=float("-inf"))

    # 2. Raw conversion captures NaN/+Inf/-Inf as clear errors without crashing.
    raw = ExtractedInvoiceRaw(
        vendor_name="Test Vendor",
        invoice_number="INV-99",
        invoice_date="2026-12-01",
        due_date="2026-12-15",
        line_items=[
            RawLineItem(
                description="Item",
                quantity=1.0,
                unit_price=float("nan"),
                line_total=10.0,
            )
        ],
        subtotal=float("inf"),
        tax_amount=float("-inf"),
        grand_total=10.0,
    )
    invoice, parsing_errors = convert_raw_invoice(raw)

    assert invoice.line_items[0].unit_price is None
    assert invoice.subtotal is None
    assert invoice.tax_amount is None
    assert len(parsing_errors) == 3
    assert all("non-finite" in err for err in parsing_errors)


def test_invalid_financial_strings_handled_without_crashing() -> None:
    # model_construct simulates unexpected string data reaching raw conversion.
    raw_item = RawLineItem.model_construct(
        description="Consulting",
        quantity="two",
        unit_price="$100",
        line_total=200.0,
    )
    raw = ExtractedInvoiceRaw.model_construct(
        vendor_name="Acme Corp",
        invoice_number="INV-500",
        invoice_date="2026-12-01",
        due_date="2026-12-15",
        currency="USD",
        line_items=[raw_item],
        subtotal="N/A",
        tax_amount=20.0,
        grand_total=220.0,
    )

    invoice, result = validate_raw_invoice(raw)

    assert invoice.subtotal is None
    assert invoice.line_items[0].quantity is None
    assert invoice.line_items[0].unit_price is None
    assert result.triage_status == config.TRIAGE_REVIEW_LABEL
    assert any("Invalid subtotal" in err for err in result.errors)
    assert any("Invalid line item 1 quantity" in err for err in result.errors)
    assert any("Invalid line item 1 unit_price" in err for err in result.errors)
