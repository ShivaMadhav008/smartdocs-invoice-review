# REQUIREMENTS.md — SmartDocs Invoice Review Assistant

**Challenge:** *The Invoice That Almost Got Paid* (SmartDocs — Associate Developer, Early Careers)
**Candidate:** Kolluri Shiva Madhav (B.Tech CSE — AI & ML, 2026)
**Status:** Planning Phase (no application code written yet)
**Submission Deadline:** Sunday, January 3, 2027, at 1:25 PM IST

## 1. Problem Statement (In Plain Words)

A city council's accounts team receives hundreds of supplier invoices every week as digital PDFs and scanned images. Clerks manually retype those details into the council's payment system, which causes typos, missed math errors, and—last month—a duplicate invoice being paid twice.

The goal is **not** to replace accounts clerks or automate payments. The goal is to build a small, trustworthy web application that uses AI to extract structured invoice data, applies deterministic checks to flag math errors, missing fields, and potential duplicates, and puts every invoice in front of a human clerk who always makes the final decision.

## 2. Functional Requirements

| ID | Requirement | Priority | Acceptance Criteria |
| --- | --- | --- | --- |
| FR-01 | **Upload Invoice** | Must (MVP) | Clerk can upload a single invoice file in PDF, PNG, JPG, or JPEG format via the web UI (with a clear max file size limit, e.g., 10 MB). |
| FR-02 | **Structured Field Extraction** | Must (MVP) | App extracts: `vendor_name`, `invoice_number`, `invoice_date`, `due_date`, `currency`, `line_items` (description, quantity, unit price, line total), `subtotal`, `tax_amount`, and `grand_total`. |
| FR-03 | **Side-by-Side Clear Display** | Must (MVP) | Original document preview (rendered image/page) and structured extracted fields (header fields + line-items table + totals) are displayed clearly on one screen so a clerk can verify at a glance. |
| FR-04 | **Deterministic Validation** | Must (MVP) | Pure Python validation checks: missing required fields, valid date formats (`due_date >= invoice_date`), non-negative numeric values, line-item math (`qty * unit_price == line_total`), subtotal (`sum(line_totals) == subtotal`), and grand total (`subtotal + tax_amount == grand_total`) within a small rounding tolerance (e.g., `0.02`). |
| FR-05 | **Duplicate Detection** | Must (MVP) | Checks newly uploaded invoices against previously stored records in SQLite using: (1) exact normalized `vendor_name` + `invoice_number` match, and (2) exact file SHA-256 hash match, plus (3) potential fuzzy match warning (same `vendor_name` + same `grand_total` + close `invoice_date`, e.g., within 7 days). |
| FR-06 | **Triage Status Badge** | Must (MVP) | Every invoice is clearly labeled **`Appears Safe to Proceed (Human Verification Required)`** or **`Requires Human Review`** with plain-English reasons listing every triggered flag. |
| FR-07 | **Human-in-the-Loop Decision Log** | Must (MVP) | Clerk can inspect/edit extracted fields if the AI misread something, add an optional reviewer note, and explicitly click **Mark as Reviewed — Safe for Payment System** or **Flag / Hold for Follow-Up**. No invoice is ever auto-approved or paid. |
| FR-08 | **Invoice History & Search** | Must (MVP) | Simple table view showing previously processed invoices, timestamps, vendor, invoice number, total, triage status, duplicate flags, and human review status. |
| FR-09 | **Graceful Error Handling** | Must (MVP) | Corrupt files, unsupported file types, API timeouts, or quota (`429`) errors display a helpful message without crashing the app or losing existing records. |
| FR-10 | **Export Reviewed Record** | Nice-to-Have | Allow downloading the verified structured JSON/CSV for manual import into the council's payment system (only if time permits after core MVP). |

### Explicit Non-Goal (Hard Safety Rule)
- **Zero auto-approval or auto-payment:** The application has no payment gateway integration, no ERP write-back, and no code path that automatically marks an invoice as approved or paid. Every status requires an explicit human action.

## 3. Non-Functional Requirements

- **Explainability & Auditability:** Every warning (e.g., *"Line item sum (450.00) does not match stated subtotal (480.00); difference = -30.00"*) must show the exact numbers compared so a clerk can trust why it was flagged.
- **Understandability for Code Review:** Modular, beginner-friendly Python code split into clear responsibilities (UI, extraction, validation, duplicate detection, database). No over-engineered frameworks or microservices.
- **Reliability & Graceful Degradation:** Deterministic validation and duplicate detection run in pure Python with zero dependency on external AI uptime. Invalid AI JSON is caught via Pydantic schema validation.
- **Security & Privacy:** API keys are stored only in `.env` (local) or hosting platform secrets (never committed to Git). No real personal or bank data is sent to the free-tier Gemini API (see `ARCHITECTURE.md` for details).
- **Performance (MVP Target):** Typical single-page invoice processing completes in ~5–15 seconds depending on Gemini API latency. (No SLA guarantee on free-tier APIs.)
- **Cost:** Must run on free tiers / local setup with zero mandatory cloud bills for evaluation.
- **Portability:** Runs locally with a simple `pip install -r requirements.txt && streamlit run app.py` command and optionally deploys to Streamlit Community Cloud.

## 4. End-to-End User Workflow

1. **Upload:** Clerk opens the app and uploads a supplier invoice (PDF, PNG, JPG, or JPEG).
2. **Pre-check & Hash:** App validates file type/size and computes a SHA-256 hash to catch exact re-uploads immediately before even spending an AI API call.
3. **Preview & Extract:** App renders page preview(s) for visual inspection and sends the invoice document/image to the Gemini API using a strict Pydantic JSON schema to extract structured fields.
4. **Validate (Deterministic Python):** Pure Python checks missing fields, date logic, line-item math, subtotal math, and grand total math.
5. **Duplicate Check (SQLite Query):** App compares normalized vendor name, invoice number, total amount, and invoice date against previously recorded invoices.
6. **Triage & Display:** App computes a triage recommendation (`Appears Safe to Proceed` vs. `Requires Human Review`) with itemized reasons and displays the preview alongside editable extracted fields.
7. **Human Review & Record:** Clerk compares the extracted values to the original invoice, corrects any AI misreads (which triggers re-validation!), writes an optional note, and records their human decision in SQLite.

## 5. MVP Scope vs. Deferred Features

### In Scope (4–6 Hour Build)
- Single-invoice upload (PDF, PNG, JPG, JPEG; focus on 1–3 page invoices).
- Gemini API multimodal structured extraction (handles both digital PDFs and scanned images without heavy OS-level OCR binaries).
- Pydantic schema validation for extracted JSON.
- Pure Python deterministic math, date, and missing-field checks.
- Exact file-hash, exact vendor+invoice-number, and fuzzy vendor+amount+date duplicate detection.
- Side-by-side preview, editable review form, human decision buttons, and SQLite history table.
- Pre-loaded synthetic seed option (or easy reset) for repeatable demos.
- Automated `pytest` unit tests for validation and duplicate detection logic.

### Out of Scope (Mention Under "What I'd Do Next")
- Batch/bulk folder upload and email inbox auto-ingestion.
- User authentication, roles, and multi-tenant permissions (clerk vs. manager approval thresholds).
- Direct ERP / council payment-system API integration.
- Purchase order (PO) three-way matching (Invoice vs. PO vs. Goods Receipt Note).
- Supplier master-data registry & bank-account-change fraud alerts.
- Production PostgreSQL database, persistent encrypted object storage, and full immutable audit trail.
- Multi-currency FX conversion and region-specific tax-ID (e.g., GST/VAT) online verification.
