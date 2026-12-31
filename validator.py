"""Deterministic Python validation for extracted invoices.

Why this module never calls an AI API:
- LLMs can make arithmetic mistakes, invent missing numbers, or skip checks.
- All financial math uses Python's `decimal.Decimal` (never float arithmetic)
  with an explicit rounding tolerance (`config.ROUNDING_TOLERANCE = 0.02`).
- Every warning shows the expected value, stated value, and exact difference
  so a human clerk can trust and verify the flag immediately.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Any, Optional, Sequence

import config
from schemas import (
    DuplicateMatch,
    ExtractedInvoice,
    ExtractedInvoiceRaw,
    LineItem,
    ValidationResult,
)

_ZERO = Decimal("0")
_TWO_DP = Decimal("0.01")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _fmt(value: Decimal) -> str:
    """Format a Decimal to 2 decimal places for clear human-readable messages."""
    return str(value.quantize(_TWO_DP, rounding=ROUND_HALF_UP))


def parse_decimal_strict(
    value: Any,
    field_label: str,
) -> tuple[Optional[Decimal], Optional[str]]:
    """Convert a raw value into a finite Decimal using `Decimal(str(value))`.

    Returns `(decimal_value, error_message)`. Never crashes on bad inputs:
    non-numeric strings, booleans, `NaN`, and `+/-Infinity` produce `(None, msg)`.
    """
    if value is None:
        return None, None
    if isinstance(value, bool):
        return None, f"Invalid {field_label}: boolean value is not a valid number."
    if isinstance(value, str):
        cleaned = value.strip()
        if cleaned == "":
            return None, None
        raw_for_decimal: Any = cleaned
    elif isinstance(value, (int, float, Decimal)):
        raw_for_decimal = value
    else:
        return (
            None,
            f"Invalid {field_label}: unsupported value type '{type(value).__name__}'.",
        )

    try:
        dec = Decimal(str(raw_for_decimal))
    except (InvalidOperation, ValueError, TypeError):
        return None, f"Invalid {field_label}: '{value}' is not a valid number."

    if not dec.is_finite():
        return (
            None,
            f"Invalid {field_label}: non-finite value '{value}' is not allowed.",
        )
    return dec, None


def parse_date_strict(
    value: Optional[str],
    field_label: str,
) -> tuple[Optional[date], Optional[str]]:
    """Parse a date strictly in `YYYY-MM-DD` format without guessing.

    Ambiguous formats like `01/02/2026` or malformed dates like `2026-13-45`
    are flagged clearly instead of silently misinterpreting day vs. month.
    """
    if value is None:
        return None, None
    if isinstance(value, datetime):
        return value.date(), None
    if isinstance(value, date):
        return value, None
    if not isinstance(value, str):
        return None, f"Invalid {field_label}: expected YYYY-MM-DD date string."

    cleaned = value.strip()
    if cleaned == "":
        return None, None

    if not _ISO_DATE_RE.match(cleaned):
        return (
            None,
            f"Invalid {field_label} '{cleaned}': expected strict YYYY-MM-DD format.",
        )

    try:
        parsed = datetime.strptime(cleaned, "%Y-%m-%d").date()
        return parsed, None
    except ValueError:
        return (
            None,
            f"Invalid {field_label} '{cleaned}': not a real calendar date (expected YYYY-MM-DD).",
        )


def convert_raw_invoice(
    raw: ExtractedInvoiceRaw,
) -> tuple[ExtractedInvoice, list[str]]:
    """Convert raw AI output (`ExtractedInvoiceRaw`) into `ExtractedInvoice`.

    Returns `(converted_invoice, parsing_errors)`. Invalid numbers, non-finite
    values (`NaN`, `Infinity`), and malformed dates are captured as clear error
    messages and replaced with `None` so validation can finish safely.
    """
    parsing_errors: list[str] = []

    vendor_name = raw.vendor_name.strip() if raw.vendor_name and raw.vendor_name.strip() else None
    invoice_number = (
        raw.invoice_number.strip()
        if raw.invoice_number and raw.invoice_number.strip()
        else None
    )
    currency = raw.currency.strip() if raw.currency and raw.currency.strip() else None

    invoice_date, inv_date_err = parse_date_strict(raw.invoice_date, "invoice_date")
    if inv_date_err:
        parsing_errors.append(inv_date_err)

    due_date, due_date_err = parse_date_strict(raw.due_date, "due_date")
    if due_date_err:
        parsing_errors.append(due_date_err)

    subtotal, subtotal_err = parse_decimal_strict(raw.subtotal, "subtotal")
    if subtotal_err:
        parsing_errors.append(subtotal_err)

    tax_amount, tax_err = parse_decimal_strict(raw.tax_amount, "tax_amount")
    if tax_err:
        parsing_errors.append(tax_err)

    grand_total, total_err = parse_decimal_strict(raw.grand_total, "grand_total")
    if total_err:
        parsing_errors.append(total_err)

    line_items: list[LineItem] = []
    for idx, raw_item in enumerate(raw.line_items, start=1):
        desc = (raw_item.description or "").strip()
        qty, qty_err = parse_decimal_strict(raw_item.quantity, f"line item {idx} quantity")
        if qty_err:
            parsing_errors.append(qty_err)

        unit_price, price_err = parse_decimal_strict(
            raw_item.unit_price, f"line item {idx} unit_price"
        )
        if price_err:
            parsing_errors.append(price_err)

        line_total, line_total_err = parse_decimal_strict(
            raw_item.line_total, f"line item {idx} line_total"
        )
        if line_total_err:
            parsing_errors.append(line_total_err)

        line_items.append(
            LineItem(
                description=desc,
                quantity=qty,
                unit_price=unit_price,
                line_total=line_total,
            )
        )

    invoice = ExtractedInvoice(
        vendor_name=vendor_name,
        invoice_number=invoice_number,
        invoice_date=invoice_date,
        due_date=due_date,
        currency=currency,
        line_items=line_items,
        subtotal=subtotal,
        tax_amount=tax_amount,
        grand_total=grand_total,
    )
    return invoice, parsing_errors


def _has_error_for_field(errors: Sequence[str], field_name: str) -> bool:
    """Return True if a parsing error already mentioned `field_name`."""
    needle = f"Invalid {field_name}"
    return any(needle in msg for msg in errors)


def _is_valid_line_item(item: LineItem) -> bool:
    """A line item counts as valid if it has a description or a line total."""
    has_text = bool(item.description and item.description.strip())
    has_amount = (
        item.line_total is not None
        or (item.quantity is not None and item.unit_price is not None)
    )
    return has_text or has_amount


def validate_invoice(
    invoice: ExtractedInvoice,
    duplicate_matches: Optional[Sequence[DuplicateMatch]] = None,
    parsing_errors: Optional[Sequence[str]] = None,
    page_count: Optional[int] = None,
    tolerance: Optional[Decimal] = None,
) -> ValidationResult:
    """Run all deterministic validation rules on an `ExtractedInvoice`.

    Returns a structured `ValidationResult`. Even when zero issues are found,
    the status explicitly reminds the clerk that human verification is required.
    """
    tol = config.ROUNDING_TOLERANCE if tolerance is None else tolerance
    errors: list[str] = list(parsing_errors) if parsing_errors else []
    warnings: list[str] = []
    dups: list[DuplicateMatch] = list(duplicate_matches) if duplicate_matches else []

    # 1. PDF page count warning (soft guideline for >3 pages)
    if page_count is not None and page_count > config.PDF_PAGE_WARNING_THRESHOLD:
        warnings.append(
            f"PDF has {page_count} pages (exceeds {config.PDF_PAGE_WARNING_THRESHOLD}-page "
            "review guideline) — please inspect all pages carefully."
        )

    # 2. Required core fields (per config.REQUIRED_FIELDS + at least one valid line item)
    if not (invoice.vendor_name and invoice.vendor_name.strip()):
        errors.append("Missing required field: vendor_name.")

    if not (invoice.invoice_number and invoice.invoice_number.strip()):
        errors.append("Missing required field: invoice_number.")

    if invoice.invoice_date is None and not _has_error_for_field(errors, "invoice_date"):
        errors.append("Missing required field: invoice_date.")

    if invoice.grand_total is None and not _has_error_for_field(errors, "grand_total"):
        errors.append("Missing required field: grand_total.")

    if not invoice.line_items:
        errors.append("Missing required field: at least one line item is required.")
    elif not any(_is_valid_line_item(item) for item in invoice.line_items):
        errors.append("Missing required field: no valid line items found.")

    # 3. Optional fields & approved conservative tax policy
    if invoice.due_date is None and not _has_error_for_field(errors, "due_date"):
        warnings.append("Missing due_date — please confirm the payment due date.")

    if invoice.tax_amount is None and not _has_error_for_field(errors, "tax_amount"):
        warnings.append(config.MISSING_TAX_MESSAGE)

    # 4. Non-finite guard (defensive check if invoice bypassed Pydantic validators)
    finite_checks: list[tuple[str, Optional[Decimal]]] = [
        ("subtotal", invoice.subtotal),
        ("tax_amount", invoice.tax_amount),
        ("grand_total", invoice.grand_total),
    ]
    non_finite_fields: set[str] = set()
    for field_name, value in finite_checks:
        if value is not None and not value.is_finite():
            errors.append(
                f"Invalid {field_name}: non-finite value '{value}' is not allowed."
            )
            non_finite_fields.add(field_name)

    # 5. Non-negative checks for header amounts and line items
    for field_name, value in finite_checks:
        if value is not None and field_name not in non_finite_fields and value < _ZERO:
            errors.append(
                f"Negative {field_name} ({_fmt(value)}) is not allowed."
            )

    line_totals_present: list[Decimal] = []
    for idx, item in enumerate(invoice.line_items, start=1):
        label = item.description.strip() if item.description and item.description.strip() else "unnamed"
        item_non_finite = False

        for attr_name, val in (
            ("quantity", item.quantity),
            ("unit_price", item.unit_price),
            ("line_total", item.line_total),
        ):
            if val is not None and not val.is_finite():
                errors.append(
                    f"Invalid line item {idx} {attr_name}: non-finite value '{val}' is not allowed."
                )
                item_non_finite = True
            elif val is not None and val < _ZERO:
                errors.append(
                    f"Line item {idx} ({label}) has negative {attr_name} ({_fmt(val)})."
                )

        if item_non_finite:
            continue

        # Line-item arithmetic: quantity * unit_price = line_total
        if (
            item.quantity is not None
            and item.unit_price is not None
            and item.line_total is not None
        ):
            expected_line = item.quantity * item.unit_price
            diff = abs(expected_line - item.line_total)
            if diff > tol:
                errors.append(
                    f"Line item {idx} ({label}) mismatch: expected {_fmt(expected_line)}, "
                    f"stated {_fmt(item.line_total)}, difference {_fmt(diff)}."
                )

        if item.line_total is not None:
            line_totals_present.append(item.line_total)

    # 6. Date consistency check
    if invoice.invoice_date is not None and invoice.due_date is not None:
        if invoice.due_date < invoice.invoice_date:
            errors.append(
                f"Date order error: due_date ({invoice.due_date.isoformat()}) is earlier "
                f"than invoice_date ({invoice.invoice_date.isoformat()})."
            )

    # 7. Subtotal & Grand total arithmetic (exact Decimal)
    computed_line_totals_sum: Optional[Decimal] = (
        sum(line_totals_present, _ZERO) if line_totals_present else None
    )

    subtotal_val = (
        invoice.subtotal
        if invoice.subtotal is not None and "subtotal" not in non_finite_fields
        else None
    )
    tax_val = (
        invoice.tax_amount
        if invoice.tax_amount is not None and "tax_amount" not in non_finite_fields
        else None
    )
    grand_total_val = (
        invoice.grand_total
        if invoice.grand_total is not None and "grand_total" not in non_finite_fields
        else None
    )

    # 7a. Subtotal check when present
    if subtotal_val is not None and computed_line_totals_sum is not None:
        sub_diff = abs(computed_line_totals_sum - subtotal_val)
        if sub_diff > tol:
            errors.append(
                f"Subtotal mismatch: expected {_fmt(computed_line_totals_sum)}, "
                f"stated {_fmt(subtotal_val)}, difference {_fmt(sub_diff)}."
            )

    # 7b. Grand total check
    computed_grand_total: Optional[Decimal] = None
    if subtotal_val is not None and tax_val is not None:
        computed_grand_total = subtotal_val + tax_val
    elif subtotal_val is not None and tax_val is None:
        # Still compare subtotal to grand total so unexplained gaps are caught;
        # missing tax itself is already flagged by config.MISSING_TAX_MESSAGE.
        computed_grand_total = subtotal_val
    elif subtotal_val is None and computed_line_totals_sum is not None:
        if tax_val is not None and tax_val > _ZERO:
            computed_grand_total = computed_line_totals_sum + tax_val
        else:
            # Subtotal absent and tax missing or zero -> sum(line_totals) vs grand_total
            computed_grand_total = computed_line_totals_sum

    if computed_grand_total is not None and grand_total_val is not None:
        grand_diff = abs(computed_grand_total - grand_total_val)
        if grand_diff > tol:
            errors.append(
                f"Grand total mismatch: expected {_fmt(computed_grand_total)}, "
                f"stated {_fmt(grand_total_val)}, difference {_fmt(grand_diff)}."
            )

    # 8. Triage decision — any error, warning, or duplicate requires human review.
    has_any_flag = bool(errors or warnings or dups)
    triage_status = (
        config.TRIAGE_REVIEW_LABEL if has_any_flag else config.TRIAGE_SAFE_LABEL
    )

    return ValidationResult(
        triage_status=triage_status,
        errors=errors,
        warnings=warnings,
        duplicate_matches=dups,
        computed_line_totals_sum=computed_line_totals_sum,
        computed_grand_total=computed_grand_total,
        requires_override_note=has_any_flag,
    )


def validate_raw_invoice(
    raw: ExtractedInvoiceRaw,
    duplicate_matches: Optional[Sequence[DuplicateMatch]] = None,
    page_count: Optional[int] = None,
    tolerance: Optional[Decimal] = None,
) -> tuple[ExtractedInvoice, ValidationResult]:
    """Convenience helper: convert raw AI output and validate in one step."""
    invoice, parsing_errors = convert_raw_invoice(raw)
    result = validate_invoice(
        invoice=invoice,
        duplicate_matches=duplicate_matches,
        parsing_errors=parsing_errors,
        page_count=page_count,
        tolerance=tolerance,
    )
    return invoice, result
