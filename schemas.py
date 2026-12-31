"""Pydantic data models separating raw AI output from validated app data.

Why two separate extraction models?
- `ExtractedInvoiceRaw` (used with Gemini's Structured Outputs in Phase 3)
  uses only simple `Optional[str]` and `Optional[float]` types so Gemini's
  JSON schema works reliably and odd text (like "12 Dec 2026" or "N/A") does
  not crash parsing.
- `ExtractedInvoice` and `LineItem` (used by Python validation, duplicate
  checking, SQLite, and the UI) store exact `Decimal` amounts for safe
  financial arithmetic and proper `date` objects for date comparisons.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, field_validator


def _to_decimal_or_none(value: Any) -> Optional[Decimal]:
    """Convert numeric input to an exact finite Decimal without float noise.

    Example: `Decimal(0.1)` produces `0.10000000000000000555...`, whereas
    `Decimal(str(0.1))` produces the clean value `Decimal('0.1')`.
    Non-finite values (`NaN`, `Infinity`, `-Infinity`) are rejected.
    """
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("Boolean value is not a valid numeric amount.")
    if isinstance(value, Decimal):
        result = value
    elif isinstance(value, (int, float)):
        result = Decimal(str(value))
    elif isinstance(value, str):
        cleaned = value.strip()
        if cleaned == "":
            return None
        try:
            result = Decimal(cleaned)
        except InvalidOperation as exc:
            raise ValueError(f"Could not parse '{value}' as a Decimal number.") from exc
    else:
        raise ValueError(f"Unsupported numeric value type: {type(value).__name__}")

    if not result.is_finite():
        raise ValueError(f"Non-finite numeric value '{value}' is not allowed.")
    return result


# ------------------------------------------------------------------------------
# 1. Raw AI Extraction Models (simple types for Gemini Structured Outputs)
# ------------------------------------------------------------------------------
class RawLineItem(BaseModel):
    """Single invoice line item exactly as returned by the Gemini API."""

    description: Optional[str] = Field(
        default=None,
        description="Item or service description. Return null if unreadable.",
    )
    quantity: Optional[float] = Field(
        default=None,
        description="Numeric quantity only, or null if not shown.",
    )
    unit_price: Optional[float] = Field(
        default=None,
        description="Numeric unit price without currency symbol, or null if not shown.",
    )
    line_total: Optional[float] = Field(
        default=None,
        description="Numeric line total without currency symbol, or null if not shown.",
    )


class ExtractedInvoiceRaw(BaseModel):
    """Raw structured invoice output expected from Gemini.

    Uses only simple JSON types (`str`, `float`, `list`) for schema reliability.
    Missing or unreadable values must be `null` rather than invented.
    """

    vendor_name: Optional[str] = Field(
        default=None,
        description="Supplier or vendor legal/business name, or null if missing.",
    )
    invoice_number: Optional[str] = Field(
        default=None,
        description="Invoice identifier/number exactly as shown, or null if missing.",
    )
    invoice_date: Optional[str] = Field(
        default=None,
        description="Invoice issue date in YYYY-MM-DD format if clearly readable, otherwise the raw date text or null.",
    )
    due_date: Optional[str] = Field(
        default=None,
        description="Payment due date in YYYY-MM-DD format if clearly readable, otherwise the raw date text or null.",
    )
    currency: Optional[str] = Field(
        default=None,
        description="Currency code or symbol (e.g., USD, GBP, INR) if stated, or null.",
    )
    line_items: list[RawLineItem] = Field(
        default_factory=list,
        description="List of billed line items shown on the invoice.",
    )
    subtotal: Optional[float] = Field(
        default=None,
        description="Subtotal before tax as a plain number, or null if not stated.",
    )
    tax_amount: Optional[float] = Field(
        default=None,
        description="Total tax amount (e.g., VAT/GST/Sales Tax) as a plain number, or null if not stated.",
    )
    grand_total: Optional[float] = Field(
        default=None,
        description="Final total amount due as a plain number, or null if missing.",
    )


# ------------------------------------------------------------------------------
# 2. Validated Application Models (exact Decimal math & typed dates)
# ------------------------------------------------------------------------------
class LineItem(BaseModel):
    """Structured line item used inside deterministic Python validation and UI.

    Numeric fields allow `None` so missing values can be reported clearly as
    review flags by `validator.py` instead of crashing model creation.
    """

    description: str = ""
    quantity: Optional[Decimal] = None
    unit_price: Optional[Decimal] = None
    line_total: Optional[Decimal] = None

    @field_validator("quantity", "unit_price", "line_total", mode="before")
    @classmethod
    def _coerce_decimal(cls, value: Any) -> Optional[Decimal]:
        return _to_decimal_or_none(value)


class ExtractedInvoice(BaseModel):
    """Application invoice model after converting raw AI output to strict types.

    Optional fields allow invoices with missing data (e.g., missing invoice
    number, due date, or tax) to pass into `validator.py`, which produces
    plain-English explanations for the human clerk.
    """

    vendor_name: Optional[str] = None
    invoice_number: Optional[str] = None
    invoice_date: Optional[date] = None
    due_date: Optional[date] = None
    currency: Optional[str] = None
    line_items: list[LineItem] = Field(default_factory=list)
    subtotal: Optional[Decimal] = None
    tax_amount: Optional[Decimal] = None
    grand_total: Optional[Decimal] = None

    @field_validator("subtotal", "tax_amount", "grand_total", mode="before")
    @classmethod
    def _coerce_decimal(cls, value: Any) -> Optional[Decimal]:
        return _to_decimal_or_none(value)


# ------------------------------------------------------------------------------
# 3. Duplicate Detection & Validation Result Models
# ------------------------------------------------------------------------------
class DuplicateMatch(BaseModel):
    """A single potential or exact duplicate found in SQLite history."""

    match_type: Literal[
        "exact_file_hash",
        "vendor_invoice_number",
        "near_duplicate_amount_date",
    ]
    risk_level: Literal["high", "medium"]
    matched_record_id: int
    matched_vendor_name: Optional[str] = None
    matched_invoice_number: Optional[str] = None
    matched_invoice_date: Optional[date] = None
    matched_grand_total: Optional[Decimal] = None
    reason: str

    @field_validator("matched_grand_total", mode="before")
    @classmethod
    def _coerce_decimal(cls, value: Any) -> Optional[Decimal]:
        return _to_decimal_or_none(value)


class ValidationResult(BaseModel):
    """Complete deterministic validation and duplicate-triage summary.

    The app never auto-approves or auto-pays invoices. Even the safest status
    explicitly reminds the clerk that human verification is required.
    """

    triage_status: Literal[
        "Appears Safe to Proceed (Human Verification Required)",
        "Requires Human Review",
    ]
    errors: list[str] = Field(
        default_factory=list,
        description="Definite issues such as missing required fields, bad dates, negative values, or math mismatches.",
    )
    warnings: list[str] = Field(
        default_factory=list,
        description="Caution items such as missing due date, missing tax, or >3 page PDF warning.",
    )
    duplicate_matches: list[DuplicateMatch] = Field(default_factory=list)
    computed_line_totals_sum: Optional[Decimal] = None
    computed_grand_total: Optional[Decimal] = None
    requires_override_note: bool = Field(
        default=False,
        description="True when a clerk must provide a short note to override flagged warnings and mark the invoice safe.",
    )

    @field_validator("computed_line_totals_sum", "computed_grand_total", mode="before")
    @classmethod
    def _coerce_decimal(cls, value: Any) -> Optional[Decimal]:
        return _to_decimal_or_none(value)
