"""SQLite persistence layer for invoice review records and audit history.

Design highlights:
- Uses parameterized `?` placeholders everywhere (prevents SQL injection).
- Stores `original_ai_json` separately from `final_json` so clerks' manual
  corrections never overwrite the original AI extraction audit record.
- Stores decimal amounts as strings to avoid SQLite binary-float rounding loss.
- Accepts an optional `db_path` in every function so pytest tests run safely
  on temporary databases without touching the project's `invoices.db`.
- Never auto-approves or pays invoices; marking a flagged invoice as
  `reviewed_safe` strictly requires a non-empty `reviewer_note`.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterator, Optional, Union

from pydantic import BaseModel

import config
from duplicate_checker import normalize_invoice_number, normalize_vendor_name
from schemas import ExtractedInvoice, ValidationResult

ALLOWED_HUMAN_DECISIONS: tuple[str, ...] = (
    "pending",
    "reviewed_safe",
    "flagged_hold",
)

_CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS invoices (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_name TEXT NOT NULL,
    file_hash TEXT NOT NULL,
    page_count INTEGER NOT NULL DEFAULT 1,
    original_ai_json TEXT NOT NULL,
    final_json TEXT NOT NULL,
    was_manually_edited INTEGER NOT NULL DEFAULT 0,
    vendor_name TEXT,
    vendor_name_normalized TEXT NOT NULL DEFAULT '',
    invoice_number TEXT,
    invoice_number_normalized TEXT NOT NULL DEFAULT '',
    invoice_date TEXT,
    due_date TEXT,
    currency TEXT,
    subtotal TEXT,
    tax_amount TEXT,
    grand_total TEXT,
    triage_status TEXT NOT NULL,
    validation_flags_json TEXT NOT NULL DEFAULT '{}',
    duplicate_flags_json TEXT NOT NULL DEFAULT '[]',
    human_decision TEXT NOT NULL DEFAULT 'pending'
        CHECK (human_decision IN ('pending', 'reviewed_safe', 'flagged_hold')),
    reviewer_note TEXT,
    created_at TEXT NOT NULL,
    reviewed_at TEXT
)
"""

_CREATE_INDEXES_SQL: tuple[str, ...] = (
    "CREATE INDEX IF NOT EXISTS idx_invoices_file_hash ON invoices(file_hash)",
    "CREATE INDEX IF NOT EXISTS idx_invoices_vendor_inv_norm "
    "ON invoices(vendor_name_normalized, invoice_number_normalized)",
)


def _resolve_db_path(db_path: Optional[Union[Path, str]]) -> Path:
    """Resolve an optional override path, defaulting to `config.DATABASE_PATH`."""
    return Path(db_path) if db_path is not None else config.DATABASE_PATH


def _utc_now_iso() -> str:
    """Return the current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _json_default(obj: Any) -> Any:
    """JSON encoder helper for Decimal, date, datetime, and Pydantic models."""
    if isinstance(obj, BaseModel):
        return obj.model_dump(mode="json")
    if isinstance(obj, Decimal):
        return str(obj)
    if isinstance(obj, (date, datetime)):
        return obj.isoformat()
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")


def _to_json_str(value: Any) -> str:
    """Safely serialize a string, dict, list, or Pydantic model into JSON text."""
    if isinstance(value, str):
        # Validate that the caller provided valid JSON text.
        json.loads(value)
        return value
    if isinstance(value, BaseModel):
        return value.model_dump_json()
    return json.dumps(value, default=_json_default)


def _serialize_date(value: Optional[Union[date, str]]) -> Optional[str]:
    """Store dates consistently as ISO `YYYY-MM-DD` strings (or NULL)."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    cleaned = str(value).strip()
    return cleaned if cleaned else None


def _serialize_decimal(value: Optional[Union[Decimal, float, int, str]]) -> Optional[str]:
    """Store financial amounts consistently as exact decimal strings (or NULL)."""
    if value is None:
        return None
    if isinstance(value, Decimal):
        return str(value)
    cleaned = str(value).strip()
    return cleaned if cleaned else None


def _extract_invoice_fields(
    invoice: Union[ExtractedInvoice, dict[str, Any], str],
) -> tuple[str, dict[str, Any]]:
    """Return `(final_json_str, field_dict)` from an invoice model, dict, or JSON str."""
    if isinstance(invoice, ExtractedInvoice):
        return invoice.model_dump_json(), invoice.model_dump()
    if isinstance(invoice, str):
        parsed = json.loads(invoice)
        if not isinstance(parsed, dict):
            raise ValueError("final_invoice JSON must represent an object.")
        return invoice, parsed
    if isinstance(invoice, dict):
        return _to_json_str(invoice), invoice
    raise ValueError(f"Unsupported invoice payload type: {type(invoice).__name__}")


def _validate_decision(human_decision: str) -> None:
    """Ensure `human_decision` is one of the allowed review states."""
    if human_decision not in ALLOWED_HUMAN_DECISIONS:
        raise ValueError(
            f"Invalid human_decision '{human_decision}'. "
            f"Allowed values: {', '.join(ALLOWED_HUMAN_DECISIONS)}."
        )


def _has_active_flags(
    validation_flags_json: str,
    duplicate_flags_json: str,
) -> bool:
    """Return True if stored validation errors/warnings or duplicate flags exist."""
    try:
        v_flags = json.loads(validation_flags_json or "{}")
    except json.JSONDecodeError:
        v_flags = {}
    try:
        d_flags = json.loads(duplicate_flags_json or "[]")
    except json.JSONDecodeError:
        d_flags = []

    if isinstance(v_flags, dict):
        if v_flags.get("errors") or v_flags.get("warnings"):
            return True
    elif isinstance(v_flags, list) and len(v_flags) > 0:
        return True

    if isinstance(d_flags, list) and len(d_flags) > 0:
        return True

    return False


def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    """Convert a SQLite row to a plain dict with Python bool for edit flag."""
    data = dict(row)
    if "was_manually_edited" in data:
        data["was_manually_edited"] = bool(data["was_manually_edited"])
    return data


def _serialize_validation_flags(validation_result: ValidationResult) -> str:
    """Serialize errors and warnings into `validation_flags_json`."""
    payload = {
        "errors": list(validation_result.errors),
        "warnings": list(validation_result.warnings),
    }
    return json.dumps(payload)


def _serialize_duplicate_flags(validation_result: ValidationResult) -> str:
    """Serialize `DuplicateMatch` objects into `duplicate_flags_json`."""
    payload = [m.model_dump(mode="json") for m in validation_result.duplicate_matches]
    return json.dumps(payload)


@contextmanager
def _get_connection(
    db_path: Optional[Union[Path, str]] = None,
) -> Iterator[sqlite3.Connection]:
    """Open an initialized SQLite connection and always close it cleanly."""
    resolved = init_db(db_path)
    conn = sqlite3.connect(str(resolved))
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Optional[Union[Path, str]] = None) -> Path:
    """Create the SQLite database file, invoices table, and indexes if missing."""
    resolved = _resolve_db_path(db_path)
    resolved.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(resolved))
    try:
        conn.execute(_CREATE_TABLE_SQL)
        for index_sql in _CREATE_INDEXES_SQL:
            conn.execute(index_sql)
        conn.commit()
    finally:
        conn.close()
    return resolved


def insert_invoice(
    file_name: str,
    file_hash: str,
    original_ai_json: Union[str, dict[str, Any], BaseModel],
    final_invoice: Union[ExtractedInvoice, dict[str, Any], str],
    validation_result: ValidationResult,
    page_count: int = 1,
    was_manually_edited: bool = False,
    human_decision: str = "pending",
    reviewer_note: Optional[str] = None,
    db_path: Optional[Union[Path, str]] = None,
) -> int:
    """Insert a newly processed invoice record and return its database ID."""
    _validate_decision(human_decision)

    validation_flags_json = _serialize_validation_flags(validation_result)
    duplicate_flags_json = _serialize_duplicate_flags(validation_result)
    cleaned_note = reviewer_note.strip() if reviewer_note and reviewer_note.strip() else None

    if (
        human_decision == "reviewed_safe"
        and _has_active_flags(validation_flags_json, duplicate_flags_json)
        and not cleaned_note
    ):
        raise ValueError(
            "A short reviewer note is required when marking a flagged invoice as safe."
        )

    orig_json_str = _to_json_str(original_ai_json)
    final_json_str, fields = _extract_invoice_fields(final_invoice)

    vendor_name = fields.get("vendor_name")
    invoice_number = fields.get("invoice_number")
    created_at = _utc_now_iso()
    reviewed_at = created_at if human_decision != "pending" else None

    sql = """
        INSERT INTO invoices (
            file_name,
            file_hash,
            page_count,
            original_ai_json,
            final_json,
            was_manually_edited,
            vendor_name,
            vendor_name_normalized,
            invoice_number,
            invoice_number_normalized,
            invoice_date,
            due_date,
            currency,
            subtotal,
            tax_amount,
            grand_total,
            triage_status,
            validation_flags_json,
            duplicate_flags_json,
            human_decision,
            reviewer_note,
            created_at,
            reviewed_at
        ) VALUES (
            ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
        )
    """
    params = (
        file_name,
        file_hash.strip().lower(),
        int(page_count),
        orig_json_str,
        final_json_str,
        1 if was_manually_edited else 0,
        vendor_name,
        normalize_vendor_name(vendor_name),
        invoice_number,
        normalize_invoice_number(invoice_number),
        _serialize_date(fields.get("invoice_date")),
        _serialize_date(fields.get("due_date")),
        fields.get("currency"),
        _serialize_decimal(fields.get("subtotal")),
        _serialize_decimal(fields.get("tax_amount")),
        _serialize_decimal(fields.get("grand_total")),
        validation_result.triage_status,
        validation_flags_json,
        duplicate_flags_json,
        human_decision,
        cleaned_note,
        created_at,
        reviewed_at,
    )

    with _get_connection(db_path) as conn:
        cursor = conn.execute(sql, params)
        return int(cursor.lastrowid)


def update_invoice_review(
    invoice_id: int,
    human_decision: str,
    reviewer_note: Optional[str] = None,
    final_invoice: Optional[Union[ExtractedInvoice, dict[str, Any], str]] = None,
    validation_result: Optional[ValidationResult] = None,
    was_manually_edited: Optional[bool] = None,
    db_path: Optional[Union[Path, str]] = None,
) -> Optional[dict[str, Any]]:
    """Update a clerk's review decision (and optional edited fields/revalidation).

    Never modifies `original_ai_json`, preserving the original AI audit trail.
    Raises `ValueError` if a clerk tries to mark a flagged invoice as
    `reviewed_safe` without providing a reviewer note.
    """
    _validate_decision(human_decision)
    existing = get_invoice_by_id(invoice_id, db_path=db_path)
    if existing is None:
        return None

    validation_flags_json = (
        _serialize_validation_flags(validation_result)
        if validation_result is not None
        else existing["validation_flags_json"]
    )
    duplicate_flags_json = (
        _serialize_duplicate_flags(validation_result)
        if validation_result is not None
        else existing["duplicate_flags_json"]
    )
    triage_status = (
        validation_result.triage_status
        if validation_result is not None
        else existing["triage_status"]
    )

    cleaned_note = reviewer_note.strip() if reviewer_note and reviewer_note.strip() else None
    if (
        human_decision == "reviewed_safe"
        and _has_active_flags(validation_flags_json, duplicate_flags_json)
        and not cleaned_note
    ):
        raise ValueError(
            "A short reviewer note is required when marking a flagged invoice as safe."
        )

    if final_invoice is not None:
        final_json_str, fields = _extract_invoice_fields(final_invoice)
        vendor_name = fields.get("vendor_name")
        invoice_number = fields.get("invoice_number")
        vendor_norm = normalize_vendor_name(vendor_name)
        inv_norm = normalize_invoice_number(invoice_number)
        inv_date = _serialize_date(fields.get("invoice_date"))
        due_date = _serialize_date(fields.get("due_date"))
        currency = fields.get("currency")
        subtotal = _serialize_decimal(fields.get("subtotal"))
        tax_amount = _serialize_decimal(fields.get("tax_amount"))
        grand_total = _serialize_decimal(fields.get("grand_total"))
        edited_flag = True if was_manually_edited is None else was_manually_edited
    else:
        final_json_str = existing["final_json"]
        vendor_name = existing["vendor_name"]
        invoice_number = existing["invoice_number"]
        vendor_norm = existing["vendor_name_normalized"]
        inv_norm = existing["invoice_number_normalized"]
        inv_date = existing["invoice_date"]
        due_date = existing["due_date"]
        currency = existing["currency"]
        subtotal = existing["subtotal"]
        tax_amount = existing["tax_amount"]
        grand_total = existing["grand_total"]
        edited_flag = (
            bool(existing["was_manually_edited"])
            if was_manually_edited is None
            else was_manually_edited
        )

    reviewed_at = _utc_now_iso() if human_decision != "pending" else None

    sql = """
        UPDATE invoices
        SET final_json = ?,
            was_manually_edited = ?,
            vendor_name = ?,
            vendor_name_normalized = ?,
            invoice_number = ?,
            invoice_number_normalized = ?,
            invoice_date = ?,
            due_date = ?,
            currency = ?,
            subtotal = ?,
            tax_amount = ?,
            grand_total = ?,
            triage_status = ?,
            validation_flags_json = ?,
            duplicate_flags_json = ?,
            human_decision = ?,
            reviewer_note = ?,
            reviewed_at = ?
        WHERE id = ?
    """
    params = (
        final_json_str,
        1 if edited_flag else 0,
        vendor_name,
        vendor_norm,
        invoice_number,
        inv_norm,
        inv_date,
        due_date,
        currency,
        subtotal,
        tax_amount,
        grand_total,
        triage_status,
        validation_flags_json,
        duplicate_flags_json,
        human_decision,
        cleaned_note,
        reviewed_at,
        invoice_id,
    )

    with _get_connection(db_path) as conn:
        conn.execute(sql, params)

    return get_invoice_by_id(invoice_id, db_path=db_path)


def get_invoice_by_id(
    invoice_id: int,
    db_path: Optional[Union[Path, str]] = None,
) -> Optional[dict[str, Any]]:
    """Retrieve a single invoice record by its primary key ID."""
    sql = "SELECT * FROM invoices WHERE id = ?"
    with _get_connection(db_path) as conn:
        row = conn.execute(sql, (invoice_id,)).fetchone()
    return _row_to_dict(row) if row is not None else None


def find_by_file_hash(
    file_hash: str,
    db_path: Optional[Union[Path, str]] = None,
) -> Optional[dict[str, Any]]:
    """Find the most recent invoice record matching an exact SHA-256 file hash."""
    cleaned_hash = (file_hash or "").strip().lower()
    if not cleaned_hash:
        return None
    sql = "SELECT * FROM invoices WHERE file_hash = ? ORDER BY id DESC LIMIT 1"
    with _get_connection(db_path) as conn:
        row = conn.execute(sql, (cleaned_hash,)).fetchone()
    return _row_to_dict(row) if row is not None else None


def list_invoices(
    limit: int = 200,
    search: Optional[str] = None,
    db_path: Optional[Union[Path, str]] = None,
) -> list[dict[str, Any]]:
    """List invoice history newest-first with optional parameterized search."""
    safe_limit = max(1, int(limit))
    query_text = (search or "").strip()

    with _get_connection(db_path) as conn:
        if query_text:
            like_pattern = f"%{query_text}%"
            sql = """
                SELECT * FROM invoices
                WHERE COALESCE(vendor_name, '') LIKE ?
                   OR COALESCE(invoice_number, '') LIKE ?
                   OR file_name LIKE ?
                   OR triage_status LIKE ?
                   OR human_decision LIKE ?
                ORDER BY id DESC
                LIMIT ?
            """
            rows = conn.execute(
                sql,
                (
                    like_pattern,
                    like_pattern,
                    like_pattern,
                    like_pattern,
                    like_pattern,
                    safe_limit,
                ),
            ).fetchall()
        else:
            sql = "SELECT * FROM invoices ORDER BY id DESC LIMIT ?"
            rows = conn.execute(sql, (safe_limit,)).fetchall()

    return [_row_to_dict(row) for row in rows]


def get_all_for_duplicate_check(
    exclude_id: Optional[int] = None,
    db_path: Optional[Union[Path, str]] = None,
) -> list[dict[str, Any]]:
    """Fetch stored invoice keys/amounts/dates for duplicate checking.

    Pass `exclude_id` when re-validating an existing record so it never flags
    itself as a duplicate.
    """
    base_cols = """
        id,
        file_name,
        file_hash,
        vendor_name,
        vendor_name_normalized,
        invoice_number,
        invoice_number_normalized,
        invoice_date,
        grand_total,
        human_decision,
        created_at
    """
    with _get_connection(db_path) as conn:
        if exclude_id is not None:
            sql = f"SELECT {base_cols} FROM invoices WHERE id != ? ORDER BY id ASC"
            rows = conn.execute(sql, (exclude_id,)).fetchall()
        else:
            sql = f"SELECT {base_cols} FROM invoices ORDER BY id ASC"
            rows = conn.execute(sql).fetchall()

    return [dict(row) for row in rows]
