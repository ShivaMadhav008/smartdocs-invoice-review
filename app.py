"""SmartDocs Invoice Review — Human-in-the-loop Streamlit web application.

Launch locally with:
    streamlit run app.py

Safety principles:
- Decision-support tool only — NEVER auto-approves or pays invoices.
- Never calls the Gemini API automatically on import, upload, or widget rerun.
- Caches raw AI extractions in `st.session_state` keyed by file SHA-256 hash.
- Preserves `original_ai_json` separately from clerk edits (`final_json`).
- Re-runs BOTH deterministic validation and duplicate checking on edit.
"""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation
from typing import Any, Optional

import pandas as pd
import streamlit as st

import config
import db
import duplicate_checker
import extractor
import preview
import seed_data
import validator
from schemas import ExtractedInvoiceRaw, RawLineItem, ValidationResult

st.set_page_config(
    page_title="SmartDocs Invoice Review",
    page_icon="🧾",
    layout="wide",
)

SAFETY_BANNER = (
    "Decision-support tool only — never auto-approves or pays invoices. "
    "A human clerk makes every final decision."
)

HEADER_FIELD_KEYS: tuple[str, ...] = (
    "vendor_name",
    "invoice_number",
    "invoice_date",
    "due_date",
    "currency",
    "subtotal",
    "tax_amount",
    "grand_total",
)

LINE_ITEM_COLUMNS: tuple[str, ...] = (
    "description",
    "quantity",
    "unit_price",
    "line_total",
)

DECISION_LABELS: dict[str, str] = {
    "pending": "Pending Review",
    "reviewed_safe": "Reviewed — Safe for Payment System",
    "flagged_hold": "Flagged / Hold for Follow-Up",
}


# ------------------------------------------------------------------------------
# State & conversion helpers (pure Python where possible)
# ------------------------------------------------------------------------------
def _init_session_state() -> None:
    """Ensure all required `st.session_state` keys exist."""
    defaults: dict[str, Any] = {
        "extraction_cache": {},
        "active_file_hash": None,
        "current_record_id": None,
        "exact_hash_match": None,
        "original_ai_json": None,
        "edited_fields": _empty_header_dict(),
        "edited_line_items_df": _empty_line_items_df(),
        "validation_result": None,
        "last_validated_snapshot": None,
        "was_manually_edited": False,
        "reviewer_note": "",
        "editor_version": 0,
        "save_feedback": None,
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


def _empty_header_dict() -> dict[str, str]:
    return {key: "" for key in HEADER_FIELD_KEYS}


def _empty_line_items_df() -> pd.DataFrame:
    return pd.DataFrame(columns=list(LINE_ITEM_COLUMNS))


def _cell_to_str(value: Any) -> str:
    """Convert any cell value (None, pandas NA/NaN, number, str) to a clean string."""
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    text = str(value).strip()
    return "" if text.lower() in ("none", "nan") else text


def _normalize_numeric_str_for_compare(value: str) -> str:
    """Normalize equivalent decimal strings (e.g., '450' vs '450.00') for edit diffing."""
    cleaned = value.strip()
    if cleaned == "":
        return ""
    try:
        dec = Decimal(cleaned)
        if dec.is_finite():
            return str(dec.normalize())
    except (InvalidOperation, ValueError):
        pass
    return cleaned


def _payload_to_editor_state(
    payload: dict[str, Any],
) -> tuple[dict[str, str], pd.DataFrame]:
    """Convert an invoice dict or JSON payload into string-safe editor controls."""
    header = {
        key: _cell_to_str(payload.get(key))
        for key in HEADER_FIELD_KEYS
    }
    raw_items = payload.get("line_items") or []
    rows: list[dict[str, str]] = []
    for item in raw_items:
        if isinstance(item, dict):
            rows.append(
                {
                    "description": _cell_to_str(item.get("description")),
                    "quantity": _cell_to_str(item.get("quantity")),
                    "unit_price": _cell_to_str(item.get("unit_price")),
                    "line_total": _cell_to_str(item.get("line_total")),
                }
            )
    df = pd.DataFrame(rows, columns=list(LINE_ITEM_COLUMNS)) if rows else _empty_line_items_df()
    return header, df


def _editor_state_to_raw(
    header: dict[str, str],
    line_items_df: pd.DataFrame,
) -> ExtractedInvoiceRaw:
    """Build an `ExtractedInvoiceRaw` using `model_construct` so invalid user
    inputs (like 'abc' or 'NaN') flow into `validator.py` without crashing."""
    def _opt_str(key: str) -> Optional[str]:
        val = header.get(key, "").strip()
        return val if val != "" else None

    raw_items: list[RawLineItem] = []
    if line_items_df is not None and not line_items_df.empty:
        for _, row in line_items_df.iterrows():
            desc = _cell_to_str(row.get("description"))
            qty = _cell_to_str(row.get("quantity"))
            price = _cell_to_str(row.get("unit_price"))
            total = _cell_to_str(row.get("line_total"))
            # Ignore completely blank rows left behind in the dynamic data editor.
            if not any((desc, qty, price, total)):
                continue
            raw_items.append(
                RawLineItem.model_construct(
                    description=desc if desc != "" else None,
                    quantity=qty if qty != "" else None,
                    unit_price=price if price != "" else None,
                    line_total=total if total != "" else None,
                )
            )

    return ExtractedInvoiceRaw.model_construct(
        vendor_name=_opt_str("vendor_name"),
        invoice_number=_opt_str("invoice_number"),
        invoice_date=_opt_str("invoice_date"),
        due_date=_opt_str("due_date"),
        currency=_opt_str("currency"),
        line_items=raw_items,
        subtotal=_opt_str("subtotal"),
        tax_amount=_opt_str("tax_amount"),
        grand_total=_opt_str("grand_total"),
    )


def _canonical_snapshot(
    header: dict[str, str],
    line_items_df: pd.DataFrame,
) -> str:
    """Create a normalized JSON snapshot for detecting edits and staleness."""
    numeric_header_keys = {"subtotal", "tax_amount", "grand_total"}
    norm_header = {
        key: (
            _normalize_numeric_str_for_compare(header.get(key, ""))
            if key in numeric_header_keys
            else header.get(key, "").strip()
        )
        for key in HEADER_FIELD_KEYS
    }
    norm_items: list[dict[str, str]] = []
    if line_items_df is not None and not line_items_df.empty:
        for _, row in line_items_df.iterrows():
            desc = _cell_to_str(row.get("description"))
            qty = _normalize_numeric_str_for_compare(_cell_to_str(row.get("quantity")))
            price = _normalize_numeric_str_for_compare(_cell_to_str(row.get("unit_price")))
            total = _normalize_numeric_str_for_compare(_cell_to_str(row.get("line_total")))
            if not any((desc, qty, price, total)):
                continue
            norm_items.append(
                {
                    "description": desc,
                    "quantity": qty,
                    "unit_price": price,
                    "line_total": total,
                }
            )
    return json.dumps({"header": norm_header, "line_items": norm_items}, sort_keys=True)


def _snapshot_from_json(json_str: Optional[str]) -> Optional[str]:
    if not json_str:
        return None
    try:
        payload = json.loads(json_str)
    except json.JSONDecodeError:
        return None
    if not isinstance(payload, dict):
        return None
    header, df = _payload_to_editor_state(payload)
    return _canonical_snapshot(header, df)


def _run_full_validation(
    raw: ExtractedInvoiceRaw,
    file_hash: str,
    page_count: int,
    exclude_id: Optional[int] = None,
) -> tuple[Any, ValidationResult]:
    """Run deterministic conversion, duplicate detection, and validation together."""
    invoice, parsing_errors = validator.convert_raw_invoice(raw)
    existing_records = db.get_all_for_duplicate_check(exclude_id=exclude_id)
    dup_matches = duplicate_checker.check_duplicates(
        invoice=invoice,
        existing_records=existing_records,
        file_hash=file_hash,
        exclude_id=exclude_id,
    )
    result = validator.validate_invoice(
        invoice=invoice,
        duplicate_matches=dup_matches,
        parsing_errors=parsing_errors,
        page_count=page_count,
    )
    return invoice, result


def _has_active_flags(result: Optional[ValidationResult]) -> bool:
    if result is None:
        return False
    return bool(result.errors or result.warnings or result.duplicate_matches)


def _max_duplicate_risk(duplicate_flags_json: str) -> str:
    try:
        flags = json.loads(duplicate_flags_json or "[]")
    except json.JSONDecodeError:
        return "None"
    if not isinstance(flags, list) or not flags:
        return "None"
    risks = {str(item.get("risk_level", "")).lower() for item in flags if isinstance(item, dict)}
    if "high" in risks:
        return "High"
    if "medium" in risks:
        return "Medium"
    return "Low"


def _is_synthetic_record(record: dict[str, Any]) -> bool:
    file_name = str(record.get("file_name") or "").lower()
    note = str(record.get("reviewer_note") or "")
    return file_name.startswith("synthetic_demo_") or seed_data.SYNTHETIC_MARKER in note


def _load_workspace_for_file(prepared: preview.PreparedInvoice) -> None:
    """Initialize workspace state when a different file is uploaded."""
    file_hash = prepared.file_hash
    st.session_state["active_file_hash"] = file_hash
    st.session_state["save_feedback"] = None
    st.session_state["editor_version"] += 1

    # 1. Exact file hash shortcut (avoid redundant Gemini API call).
    existing = db.find_by_file_hash(file_hash)
    if existing is not None:
        st.session_state["exact_hash_match"] = existing
        st.session_state["current_record_id"] = existing["id"]
        st.session_state["original_ai_json"] = existing["original_ai_json"]
        st.session_state["reviewer_note"] = existing.get("reviewer_note") or ""

        try:
            final_payload = json.loads(existing["final_json"])
        except json.JSONDecodeError:
            final_payload = {}
        header, df = _payload_to_editor_state(final_payload)
        st.session_state["edited_fields"] = header
        st.session_state["edited_line_items_df"] = df

        raw = _editor_state_to_raw(header, df)
        # Keep exclude_id=None on initial re-upload so the exact-file match
        # clearly flags `Requires Human Review` and requires an override note.
        _, val_result = _run_full_validation(
            raw=raw,
            file_hash=file_hash,
            page_count=prepared.page_count,
            exclude_id=None,
        )
        st.session_state["validation_result"] = val_result
        snap = _canonical_snapshot(header, df)
        st.session_state["last_validated_snapshot"] = snap
        orig_snap = _snapshot_from_json(existing["original_ai_json"])
        st.session_state["was_manually_edited"] = (
            orig_snap is not None and snap != orig_snap
        ) or bool(existing.get("was_manually_edited"))
        return

    # 2. Check session cache keyed by SHA-256 (avoids re-calling Gemini on reruns).
    st.session_state["exact_hash_match"] = None
    st.session_state["current_record_id"] = None
    st.session_state["reviewer_note"] = ""

    cached = st.session_state["extraction_cache"].get(file_hash)
    if cached is not None:
        orig_json = cached["original_ai_json"]
        st.session_state["original_ai_json"] = orig_json
        payload = json.loads(orig_json)
        header, df = _payload_to_editor_state(payload)
        st.session_state["edited_fields"] = header
        st.session_state["edited_line_items_df"] = df

        raw = _editor_state_to_raw(header, df)
        _, val_result = _run_full_validation(
            raw=raw,
            file_hash=file_hash,
            page_count=prepared.page_count,
            exclude_id=None,
        )
        st.session_state["validation_result"] = val_result
        snap = _canonical_snapshot(header, df)
        st.session_state["last_validated_snapshot"] = snap
        st.session_state["was_manually_edited"] = False
        return

    # 3. Brand new file — wait for clerk to explicitly click "Extract Invoice with AI".
    st.session_state["original_ai_json"] = None
    st.session_state["edited_fields"] = _empty_header_dict()
    st.session_state["edited_line_items_df"] = _empty_line_items_df()
    st.session_state["validation_result"] = None
    st.session_state["last_validated_snapshot"] = None
    st.session_state["was_manually_edited"] = False


def _apply_raw_extraction(
    prepared: preview.PreparedInvoice,
    raw: ExtractedInvoiceRaw,
) -> None:
    """Store a fresh Gemini extraction in cache/state and run deterministic checks."""
    orig_json = raw.model_dump_json()
    st.session_state["extraction_cache"][prepared.file_hash] = {
        "original_ai_json": orig_json,
        "source_type": "gemini",
    }
    st.session_state["original_ai_json"] = orig_json

    payload = raw.model_dump()
    header, df = _payload_to_editor_state(payload)
    st.session_state["edited_fields"] = header
    st.session_state["edited_line_items_df"] = df
    st.session_state["editor_version"] += 1
    st.session_state["save_feedback"] = None

    # Keep exact_hash_match duplicate check active if re-running on an existing file.
    exclude_id = (
        None
        if st.session_state["exact_hash_match"] is not None
        else st.session_state["current_record_id"]
    )
    _, val_result = _run_full_validation(
        raw=raw,
        file_hash=prepared.file_hash,
        page_count=prepared.page_count,
        exclude_id=exclude_id,
    )
    st.session_state["validation_result"] = val_result
    st.session_state["last_validated_snapshot"] = _canonical_snapshot(header, df)
    st.session_state["was_manually_edited"] = False


def _render_sidebar() -> None:
    """Render branding, mandatory safety reminder, Gemini status, and demo seed button."""
    with st.sidebar:
        st.title("SmartDocs Invoice Review")
        st.warning(SAFETY_BANNER, icon="⚠️")

        st.subheader("Gemini API Status")
        status = config.get_configuration_status()
        if status["gemini_ready"]:
            st.success(f"Configured — model: `{status['gemini_model']}`")
        else:
            st.info(
                "Gemini API is not fully configured. "
                "You can still explore saved history and synthetic demo records."
            )
        st.caption(
            f"API key set: **{'Yes' if status['gemini_api_key_set'] else 'No'}**  \n"
            f"Max upload: **{status['max_file_size_mb']} MB** | "
            f"Max PDF pages: **{status['max_pdf_pages']}**"
        )

        st.divider()
        st.subheader("Synthetic Demo Data")
        st.caption(
            "Load 3 fictional invoices to test history and duplicate checks "
            "without spending Gemini API quota."
        )
        if st.button("Load Sample Demo History", use_container_width=True):
            result = seed_data.seed_sample_invoices()
            st.success(
                f"Demo history ready: {result['inserted']} newly added, "
                f"{result['skipped']} already present."
            )


def _render_document_preview(prepared: preview.PreparedInvoice) -> None:
    """Left column: display original uploaded PDF pages or image preview."""
    st.subheader("Original Invoice")
    if prepared.page_count == 1:
        st.image(
            prepared.preview_images[0],
            caption=f"{prepared.file_name} (Page 1 of 1)",
            use_container_width=True,
        )
        return

    view_mode = st.radio(
        "Page view",
        options=["Select single page", "Show all pages"],
        horizontal=True,
        key=f"preview_mode_{st.session_state['active_file_hash']}",
    )
    if view_mode == "Select single page":
        page_num = st.selectbox(
            "Page",
            options=list(range(1, prepared.page_count + 1)),
            format_func=lambda n: f"Page {n} of {prepared.page_count}",
            key=f"preview_page_{st.session_state['active_file_hash']}",
        )
        st.image(
            prepared.preview_images[page_num - 1],
            caption=f"{prepared.file_name} (Page {page_num} of {prepared.page_count})",
            use_container_width=True,
        )
    else:
        for idx, img_bytes in enumerate(prepared.preview_images, start=1):
            st.image(
                img_bytes,
                caption=f"{prepared.file_name} (Page {idx} of {prepared.page_count})",
                use_container_width=True,
            )


def _render_triage_and_flags(val_result: ValidationResult) -> None:
    """Display clear triage status plus itemized errors, warnings, and duplicates."""
    if val_result.triage_status == config.TRIAGE_SAFE_LABEL:
        st.success(f"Status: **{val_result.triage_status}**", icon="✅")
    else:
        st.error(f"Status: **{val_result.triage_status}**", icon="🛑")

    if val_result.duplicate_matches:
        st.markdown("**Duplicate Warnings**")
        for match in val_result.duplicate_matches:
            risk_text = match.risk_level.upper()
            st.warning(
                f"**[DUPLICATE — {risk_text} RISK]** Record #{match.matched_record_id}: "
                f"{match.reason}"
            )

    if val_result.errors:
        st.markdown("**Validation Errors**")
        for err in val_result.errors:
            st.error(f"**Error:** {err}")

    if val_result.warnings:
        st.markdown("**Review Warnings**")
        for warn in val_result.warnings:
            st.warning(f"**Warning:** {warn}")

    if (
        val_result.computed_line_totals_sum is not None
        or val_result.computed_grand_total is not None
    ):
        parts: list[str] = []
        if val_result.computed_line_totals_sum is not None:
            parts.append(f"Line items sum: `{val_result.computed_line_totals_sum:.2f}`")
        if val_result.computed_grand_total is not None:
            parts.append(f"Expected grand total: `{val_result.computed_grand_total:.2f}`")
        st.caption(" | ".join(parts))


def _render_review_tab() -> None:
    """Tab 1: Upload, exact-duplicate shortcut, AI extract, side-by-side review."""
    uploaded_file = st.file_uploader(
        "Maximum 10 MB per file — PDF, PNG, JPG, JPEG",
        type=["pdf", "png", "jpg", "jpeg"],
        accept_multiple_files=False,
        max_upload_size=config.MAX_FILE_SIZE_MB,
    )

    if uploaded_file is None:
        st.info(
            "Upload a synthetic invoice to begin, or switch to **Invoice History** "
            "and click **Load Sample Demo History** in the sidebar."
        )
        return

    file_bytes = uploaded_file.getvalue()
    try:
        prepared = preview.prepare_invoice(uploaded_file.name, file_bytes)
    except preview.InvoiceFileError as exc:
        st.error(f"**Upload rejected:** {exc}")
        return

    if st.session_state["active_file_hash"] != prepared.file_hash:
        _load_workspace_for_file(prepared)

    # File metadata summary
    st.markdown(
        f"**File:** `{prepared.file_name}`  |  "
        f"**Pages:** `{prepared.page_count}`  |  "
        f"**SHA-256:** `{prepared.file_hash[:16]}...`"
    )
    for warn in prepared.warnings:
        st.warning(f"**File Warning:** {warn}")

    # Exact file hash duplicate banner
    exact_match = st.session_state["exact_hash_match"]
    if exact_match is not None:
        decision_text = DECISION_LABELS.get(
            exact_match.get("human_decision", "pending"),
            exact_match.get("human_decision", "pending"),
        )
        st.error(
            f"**Exact File Hash Duplicate — High Risk!**  \n"
            f"This exact file matches saved record **#{exact_match['id']}** "
            f"(`{exact_match['file_name']}`), current decision: **{decision_text}**. "
            "Previously saved fields were loaded to avoid wasting an API call.",
            icon="🚨",
        )

    # Action bar for explicit AI extraction (never automatic!)
    col_extract, col_info = st.columns([1, 2])
    with col_extract:
        if st.session_state["original_ai_json"] is None:
            if st.button("Extract Invoice with AI", type="primary", use_container_width=True):
                with st.spinner("Sending document to Gemini for structured extraction..."):
                    try:
                        raw = extractor.extract_invoice_data(
                            prepared.file_bytes, prepared.mime_type
                        )
                        _apply_raw_extraction(prepared, raw)
                        st.rerun()
                    except extractor.ExtractionError as exc:
                        st.error(f"**Extraction failed:** {exc}")
        elif exact_match is not None:
            if st.button("Re-run AI Extraction Anyway", use_container_width=True):
                with st.spinner("Re-running Gemini extraction..."):
                    try:
                        raw = extractor.extract_invoice_data(
                            prepared.file_bytes, prepared.mime_type
                        )
                        _apply_raw_extraction(prepared, raw)
                        st.rerun()
                    except extractor.ExtractionError as exc:
                        st.error(f"**Extraction failed:** {exc}")
        else:
            st.caption("Extraction loaded from cache (no extra API call).")
    with col_info:
        if st.session_state["original_ai_json"] is None:
            st.caption(
                "Gemini is only called when you click **Extract Invoice with AI**."
            )
        elif st.session_state["was_manually_edited"]:
            st.info("Manually edited (original AI extraction preserved separately).")

    if st.session_state["save_feedback"] is not None:
        level, msg = st.session_state["save_feedback"]
        if level == "success":
            st.success(msg)
        else:
            st.warning(msg)

    st.divider()

    # Side-by-side workspace
    left_col, right_col = st.columns([1, 1], gap="large")
    with left_col:
        _render_document_preview(prepared)

    with right_col:
        st.subheader("Extracted Details & Review")
        val_result: Optional[ValidationResult] = st.session_state["validation_result"]

        if val_result is None:
            st.info(
                "Click **Extract Invoice with AI** above to populate fields "
                "and run deterministic validation checks."
            )
            return

        _render_triage_and_flags(val_result)
        st.divider()

        # Editable header fields
        st.markdown("**Editable Invoice Fields** *(leave blank if missing; use YYYY-MM-DD for dates)*")
        ver = st.session_state["editor_version"]
        cur = st.session_state["edited_fields"]

        r1c1, r1c2 = st.columns(2)
        with r1c1:
            vendor_name = st.text_input("Vendor Name", value=cur["vendor_name"], key=f"vendor_name_{ver}")
            invoice_date = st.text_input("Invoice Date (YYYY-MM-DD)", value=cur["invoice_date"], key=f"invoice_date_{ver}")
            currency = st.text_input("Currency", value=cur["currency"], key=f"currency_{ver}")
            tax_amount = st.text_input("Tax Amount", value=cur["tax_amount"], key=f"tax_amount_{ver}")
        with r1c2:
            invoice_number = st.text_input("Invoice Number", value=cur["invoice_number"], key=f"invoice_number_{ver}")
            due_date = st.text_input("Due Date (YYYY-MM-DD)", value=cur["due_date"], key=f"due_date_{ver}")
            subtotal = st.text_input("Subtotal", value=cur["subtotal"], key=f"subtotal_{ver}")
            grand_total = st.text_input("Grand Total", value=cur["grand_total"], key=f"grand_total_{ver}")

        current_header = {
            "vendor_name": vendor_name,
            "invoice_number": invoice_number,
            "invoice_date": invoice_date,
            "due_date": due_date,
            "currency": currency,
            "subtotal": subtotal,
            "tax_amount": tax_amount,
            "grand_total": grand_total,
        }

        st.markdown("**Editable Line Items** *(add, edit, or delete rows directly)*")
        edited_df = st.data_editor(
            st.session_state["edited_line_items_df"],
            num_rows="dynamic",
            use_container_width=True,
            hide_index=True,
            column_config={
                "description": st.column_config.TextColumn("Description"),
                "quantity": st.column_config.TextColumn("Quantity"),
                "unit_price": st.column_config.TextColumn("Unit Price"),
                "line_total": st.column_config.TextColumn("Line Total"),
            },
            key=f"line_items_editor_{ver}",
        )

        current_snapshot = _canonical_snapshot(current_header, edited_df)
        is_stale = current_snapshot != st.session_state["last_validated_snapshot"]
        if is_stale:
            st.warning(
                "Fields have been edited since the last check. Click **Re-validate Edits** "
                "before recording your decision."
            )

        if st.button("Re-validate Edits", use_container_width=True):
            st.session_state["edited_fields"] = current_header
            st.session_state["edited_line_items_df"] = edited_df.copy()
            raw_edited = _editor_state_to_raw(current_header, edited_df)

            # Exclude the current saved record ID so editing never self-flags.
            rec_id = st.session_state["current_record_id"]
            _, refreshed_result = _run_full_validation(
                raw=raw_edited,
                file_hash=prepared.file_hash,
                page_count=prepared.page_count,
                exclude_id=rec_id,
            )
            st.session_state["validation_result"] = refreshed_result
            st.session_state["last_validated_snapshot"] = current_snapshot

            orig_snap = _snapshot_from_json(st.session_state["original_ai_json"])
            st.session_state["was_manually_edited"] = (
                orig_snap is not None and current_snapshot != orig_snap
            )
            st.session_state["save_feedback"] = None
            st.rerun()

        st.divider()
        st.markdown("**Human Clerk Decision** *(required — no invoice is auto-approved)*")
        has_flags = _has_active_flags(val_result) or (exact_match is not None)
        note_label = (
            "Reviewer Note (REQUIRED to mark a flagged invoice as safe)"
            if has_flags
            else "Reviewer Note (optional)"
        )
        reviewer_note = st.text_area(
            note_label,
            value=st.session_state["reviewer_note"],
            placeholder="Record verification details or why warnings were overridden...",
            key=f"reviewer_note_{ver}",
        )
        st.session_state["reviewer_note"] = reviewer_note

        btn_safe, btn_hold = st.columns(2)
        save_decision: Optional[str] = None
        with btn_safe:
            if st.button(
                "Mark as Reviewed — Safe for Payment System",
                type="primary",
                use_container_width=True,
            ):
                save_decision = "reviewed_safe"
        with btn_hold:
            if st.button(
                "Flag / Hold for Follow-Up",
                use_container_width=True,
            ):
                save_decision = "flagged_hold"

        if save_decision is not None:
            if is_stale:
                st.error(
                    "Please click **Re-validate Edits** before saving your decision "
                    "so triage status and flags match your edited values."
                )
            elif save_decision == "reviewed_safe" and has_flags and not reviewer_note.strip():
                st.error(
                    "A short reviewer note is required when marking a flagged or "
                    "duplicate invoice as safe."
                )
            else:
                try:
                    raw_final = _editor_state_to_raw(current_header, edited_df)
                    final_invoice, _ = validator.convert_raw_invoice(raw_final)
                    rec_id = st.session_state["current_record_id"]
                    if rec_id is not None:
                        updated = db.update_invoice_review(
                            invoice_id=rec_id,
                            human_decision=save_decision,
                            reviewer_note=reviewer_note,
                            final_invoice=final_invoice,
                            validation_result=val_result,
                            was_manually_edited=st.session_state["was_manually_edited"],
                        )
                        if updated is not None and exact_match is not None:
                            st.session_state["exact_hash_match"] = updated
                        saved_id = rec_id
                    else:
                        saved_id = db.insert_invoice(
                            file_name=prepared.file_name,
                            file_hash=prepared.file_hash,
                            page_count=prepared.page_count,
                            original_ai_json=st.session_state["original_ai_json"],
                            final_invoice=final_invoice,
                            validation_result=val_result,
                            was_manually_edited=st.session_state["was_manually_edited"],
                            human_decision=save_decision,
                            reviewer_note=reviewer_note,
                        )
                        st.session_state["current_record_id"] = saved_id

                    if save_decision == "reviewed_safe":
                        st.session_state["save_feedback"] = (
                            "success",
                            f"Record #{saved_id} saved as Reviewed — Safe for Payment System.",
                        )
                    else:
                        st.session_state["save_feedback"] = (
                            "warning",
                            f"Record #{saved_id} saved as Flagged / Hold for Follow-Up.",
                        )
                    st.rerun()
                except ValueError as exc:
                    st.error(str(exc))
                except Exception:
                    st.error("Could not save review decision. Please check your entries and try again.")


def _render_history_tab() -> None:
    """Tab 2: Searchable history table and full audit detail inspector."""
    st.subheader("Invoice History & Audit Log")
    records = db.list_invoices(limit=500)
    if not records:
        st.info(
            "No invoices saved yet. Upload an invoice in **Review Invoice** or "
            "click **Load Sample Demo History** in the sidebar."
        )
        return

    f1, f2, f3 = st.columns([2, 1, 1])
    with f1:
        search_text = st.text_input(
            "Search vendor or invoice number",
            placeholder="e.g., Greenfield or GF-2026-101",
        ).strip().lower()
    with f2:
        triage_filter = st.selectbox(
            "Triage Status",
            options=["All", config.TRIAGE_SAFE_LABEL, config.TRIAGE_REVIEW_LABEL],
        )
    with f3:
        decision_filter = st.selectbox(
            "Human Decision",
            options=["All", "pending", "reviewed_safe", "flagged_hold"],
            format_func=lambda v: "All" if v == "All" else DECISION_LABELS.get(v, v),
        )

    filtered: list[dict[str, Any]] = []
    for rec in records:
        if search_text:
            vendor_hay = str(rec.get("vendor_name") or "").lower()
            inv_hay = str(rec.get("invoice_number") or "").lower()
            if search_text not in vendor_hay and search_text not in inv_hay:
                continue
        if triage_filter != "All" and rec.get("triage_status") != triage_filter:
            continue
        if decision_filter != "All" and rec.get("human_decision") != decision_filter:
            continue
        filtered.append(rec)

    if not filtered:
        st.info("No invoices matched your current search or filter criteria.")
        return

    table_rows = [
        {
            "ID": rec["id"],
            "Timestamp (UTC)": rec.get("created_at") or "",
            "File Name": rec.get("file_name") or "",
            "Vendor": rec.get("vendor_name") or "—",
            "Invoice #": rec.get("invoice_number") or "—",
            "Grand Total": rec.get("grand_total") or "—",
            "Triage Status": rec.get("triage_status") or "",
            "Duplicate Risk": _max_duplicate_risk(rec.get("duplicate_flags_json") or "[]"),
            "Manually Edited": "Yes" if rec.get("was_manually_edited") else "No",
            "Human Decision": DECISION_LABELS.get(
                rec.get("human_decision", "pending"),
                rec.get("human_decision", "pending"),
            ),
            "Source": "Synthetic Demo" if _is_synthetic_record(rec) else "Uploaded",
        }
        for rec in filtered
    ]
    st.dataframe(
        pd.DataFrame(table_rows),
        use_container_width=True,
        hide_index=True,
    )

    st.divider()
    st.subheader("Record Detail Viewer")
    record_map = {rec["id"]: rec for rec in filtered}
    selected_id = st.selectbox(
        "Select invoice ID to inspect",
        options=list(record_map.keys()),
        format_func=lambda rid: (
            f"#{rid} — {record_map[rid].get('vendor_name') or 'Unknown Vendor'} "
            f"({record_map[rid].get('invoice_number') or 'No Invoice #'})"
        ),
    )
    selected = record_map[selected_id]

    if _is_synthetic_record(selected):
        st.info("This record is **Synthetic Demonstration Data** (not a real supplier invoice).")

    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Human Decision", DECISION_LABELS.get(selected["human_decision"], selected["human_decision"]))
    m2.metric("Manually Edited", "Yes" if selected.get("was_manually_edited") else "No")
    m3.metric("Duplicate Risk", _max_duplicate_risk(selected.get("duplicate_flags_json") or "[]"))
    m4.metric("Reviewed At (UTC)", selected.get("reviewed_at") or "Not yet reviewed")

    st.markdown(f"**Reviewer Note:** {selected.get('reviewer_note') or '—'}")

    with st.expander("Validation Flags", expanded=False):
        try:
            st.json(json.loads(selected.get("validation_flags_json") or "{}"))
        except json.JSONDecodeError:
            st.text(selected.get("validation_flags_json") or "{}")

    with st.expander("Duplicate Flags", expanded=False):
        try:
            st.json(json.loads(selected.get("duplicate_flags_json") or "[]"))
        except json.JSONDecodeError:
            st.text(selected.get("duplicate_flags_json") or "[]")

    j1, j2 = st.columns(2)
    with j1:
        with st.expander("Original AI JSON (Immutable Audit Copy)", expanded=False):
            try:
                st.json(json.loads(selected.get("original_ai_json") or "{}"))
            except json.JSONDecodeError:
                st.text(selected.get("original_ai_json") or "{}")
    with j2:
        with st.expander("Final Invoice JSON", expanded=False):
            try:
                st.json(json.loads(selected.get("final_json") or "{}"))
            except json.JSONDecodeError:
                st.text(selected.get("final_json") or "{}")


def main() -> None:
    db.init_db()
    _init_session_state()
    _render_sidebar()

    st.title("SmartDocs Invoice Review")
    st.caption(SAFETY_BANNER)

    tab_review, tab_history = st.tabs(["Review Invoice", "Invoice History"])
    with tab_review:
        _render_review_tab()
    with tab_history:
        _render_history_tab()


if __name__ == "__main__":
    main()
