"""Deterministic duplicate invoice detection.

Implements three layered checks against previously stored SQLite records:
1. Exact file SHA-256 hash match (High risk).
2. Normalized vendor name + normalized invoice number match (High risk).
3. Potential near-duplicate: same normalized vendor name, grand total
   within rounding tolerance (0.02), and invoice date within 7 days (Medium risk).

All checks support `exclude_id` so re-validating or editing an existing record
never flags the invoice against itself.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping, Optional, Sequence

import config
from schemas import DuplicateMatch, ExtractedInvoice

# Safe trailing legal suffixes removed ONLY at the end of a vendor name
# and ONLY when meaningful business-name text remains before the suffix.
_LEGAL_SUFFIX_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\s+private limited$"),
    re.compile(r"\s+pvt ltd$"),
    re.compile(r"\s+incorporated$"),
    re.compile(r"\s+corporation$"),
    re.compile(r"\s+limited$"),
    re.compile(r"\s+ltd$"),
    re.compile(r"\s+llc$"),
    re.compile(r"\s+llp$"),
    re.compile(r"\s+plc$"),
    re.compile(r"\s+inc$"),
    re.compile(r"\s+corp$"),
)

_NON_ALNUM_INVOICE_RE = re.compile(r"[^a-z0-9]")
_VENDOR_PUNCTUATION_RE = re.compile(r"[^a-z0-9&\s]")
_MULTI_SPACE_RE = re.compile(r"\s+")


def normalize_vendor_name(name: Optional[str]) -> str:
    """Normalize a vendor name carefully for exact key comparison.

    Steps:
    1. Lowercase and trim outer whitespace.
    2. Replace punctuation (periods, commas, hyphens, slashes, quotes) with spaces.
    3. Collapse repeated whitespace into single spaces.
    4. Strip common trailing legal suffixes (like `Ltd`, `Limited`, `Inc`, `LLC`)
       only when a non-empty business name remains.

    Example: `"ABC  Ltd."`, `"abc ltd"`, and `"ABC-LTD"` all normalize to `"abc"`.
    Distinct names like `"Smith Supplies"` and `"Smith Services"` stay distinct.
    """
    if name is None:
        return ""
    cleaned = name.strip().lower()
    if not cleaned:
        return ""

    cleaned = _VENDOR_PUNCTUATION_RE.sub(" ", cleaned)
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip()

    # Strip trailing legal suffixes repeatedly (e.g., "Acme Pvt. Ltd." -> "acme")
    # while ensuring we never turn a suffix-only name into an empty string.
    while True:
        updated = cleaned
        for pattern in _LEGAL_SUFFIX_PATTERNS:
            match = pattern.search(updated)
            if match:
                candidate = updated[: match.start()].strip()
                if candidate:
                    updated = candidate
                    break
        if updated == cleaned:
            break
        cleaned = updated

    return cleaned


def normalize_invoice_number(invoice_number: Optional[str]) -> str:
    """Normalize an invoice number by keeping lowercase letters and digits only.

    Example: `"INV-0042"`, `"inv 0042"`, and `"INV/0042"` all become `"inv0042"`.
    """
    if invoice_number is None:
        return ""
    cleaned = invoice_number.strip().lower()
    if not cleaned:
        return ""
    return _NON_ALNUM_INVOICE_RE.sub("", cleaned)


def _parse_record_date(value: Any) -> Optional[date]:
    """Safely parse a stored record date (date object or ISO YYYY-MM-DD string)."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return datetime.strptime(text, "%Y-%m-%d").date()
        except ValueError:
            return None
    return None


def _parse_record_decimal(value: Any) -> Optional[Decimal]:
    """Safely parse a stored record grand total into a finite Decimal."""
    if value is None or isinstance(value, bool):
        return None
    try:
        dec = value if isinstance(value, Decimal) else Decimal(str(value).strip())
        return dec if dec.is_finite() else None
    except (InvalidOperation, ValueError, TypeError):
        return None


def check_duplicates(
    invoice: ExtractedInvoice,
    existing_records: Sequence[Mapping[str, Any]],
    file_hash: Optional[str] = None,
    exclude_id: Optional[int] = None,
    near_duplicate_days: Optional[int] = None,
    amount_tolerance: Optional[Decimal] = None,
) -> list[DuplicateMatch]:
    """Check an invoice against stored records using all three duplicate layers.

    If a single stored record triggers multiple rules (for example, both an
    exact file hash match and a vendor+invoice-number match), only ONE
    `DuplicateMatch` is returned for that record using the strongest risk level
    and match type, with a clear combined explanation.
    """
    days_window = (
        config.NEAR_DUPLICATE_DAYS
        if near_duplicate_days is None
        else near_duplicate_days
    )
    tol = config.ROUNDING_TOLERANCE if amount_tolerance is None else amount_tolerance

    current_hash = (file_hash or "").strip().lower()
    current_vendor_norm = normalize_vendor_name(invoice.vendor_name)
    current_inv_norm = normalize_invoice_number(invoice.invoice_number)
    current_total = (
        invoice.grand_total
        if invoice.grand_total is not None and invoice.grand_total.is_finite()
        else None
    )
    current_date = invoice.invoice_date

    matches: list[DuplicateMatch] = []

    for record in existing_records:
        raw_id = record.get("id")
        if raw_id is None:
            continue
        record_id = int(raw_id)

        # Never flag an invoice as a duplicate of itself during edit/recheck.
        if exclude_id is not None and record_id == exclude_id:
            continue

        record_hash = str(record.get("file_hash") or "").strip().lower()
        record_vendor_norm = str(record.get("vendor_name_normalized") or "").strip()
        if not record_vendor_norm:
            record_vendor_norm = normalize_vendor_name(record.get("vendor_name"))

        record_inv_norm = str(record.get("invoice_number_normalized") or "").strip()
        if not record_inv_norm:
            record_inv_norm = normalize_invoice_number(record.get("invoice_number"))

        record_total = _parse_record_decimal(record.get("grand_total"))
        record_date = _parse_record_date(record.get("invoice_date"))

        # Evaluate all three layers for this candidate record.
        is_exact_hash = bool(current_hash and record_hash and current_hash == record_hash)
        is_vendor_inv = bool(
            current_vendor_norm
            and current_inv_norm
            and current_vendor_norm == record_vendor_norm
            and current_inv_norm == record_inv_norm
        )
        is_near_dup = False
        day_diff: Optional[int] = None
        amount_diff: Optional[Decimal] = None
        if (
            current_vendor_norm
            and current_vendor_norm == record_vendor_norm
            and current_total is not None
            and record_total is not None
            and current_date is not None
            and record_date is not None
        ):
            amount_diff = abs(current_total - record_total)
            day_diff = abs((current_date - record_date).days)
            if amount_diff <= tol and day_diff <= days_window:
                is_near_dup = True

        if not (is_exact_hash or is_vendor_inv or is_near_dup):
            continue

        # Emit one strongest match per stored record.
        secondary_notes: list[str] = []
        if is_exact_hash:
            match_type = "exact_file_hash"
            risk_level = "high"
            primary_reason = (
                f"Exact file SHA-256 match with record #{record_id}."
            )
            if is_vendor_inv:
                secondary_notes.append("also matches normalized vendor name and invoice number")
        elif is_vendor_inv:
            match_type = "vendor_invoice_number"
            risk_level = "high"
            primary_reason = (
                f"Normalized vendor name and invoice number match record #{record_id} "
                f"({record.get('vendor_name') or 'unknown vendor'}, "
                f"#{record.get('invoice_number') or 'unknown'})."
            )
        else:
            match_type = "near_duplicate_amount_date"
            risk_level = "medium"
            day_word = "day" if day_diff == 1 else "days"
            primary_reason = (
                f"Potential near-duplicate of record #{record_id}: same vendor "
                f"({record.get('vendor_name') or 'unknown vendor'}), "
                f"grand total within {tol:.2f} (diff {amount_diff:.2f}), "
                f"and invoice date {day_diff} {day_word} apart (within {days_window} days)."
            )

        if secondary_notes:
            reason = f"{primary_reason[:-1]} ({'; '.join(secondary_notes)})."
        else:
            reason = primary_reason

        matches.append(
            DuplicateMatch(
                match_type=match_type,
                risk_level=risk_level,
                matched_record_id=record_id,
                matched_vendor_name=record.get("vendor_name"),
                matched_invoice_number=record.get("invoice_number"),
                matched_invoice_date=record_date,
                matched_grand_total=record_total,
                reason=reason,
            )
        )

    # Sort high-risk matches before medium-risk matches for clear clerk review.
    risk_order = {"high": 0, "medium": 1}
    matches.sort(key=lambda m: (risk_order.get(m.risk_level, 2), m.matched_record_id))
    return matches
