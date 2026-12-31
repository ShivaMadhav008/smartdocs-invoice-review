# Verification Log — SmartDocs Invoice Review

**Challenge:** *The Invoice That Almost Got Paid*
**Candidate:** Kolluri Shiva Madhav
**Test Date:** December 31, 2026
**Test Data:** 100% synthetic invoices in `sample_invoices/` (see [`sample_invoices/ground_truth.md`](sample_invoices/ground_truth.md))
**Database:** `verification_test.db`

> **Integrity Notice:** Invoice History records #1–#6, their timestamps, duplicate-risk labels, manual-edit status and human decisions are based on the supplied SQLite Invoice History export. T05's saved reviewer note records that the original invoice and ground-truth reference were checked and no discrepancies were identified. The T02a exact-file duplicate test and actual Gemini API request count remain pending. No unverified metrics or accuracy percentages are claimed.

---

## 1. Expected Outcomes (Before Testing)

| Test ID | Invoice File | Expected Validation / Triage | Expected Duplicate Result | Expected API Calls (Estimate) |
|---|---|---|---|---|
| T01 | `T01_greenfield_clean.pdf` | `Appears Safe to Proceed (Human Verification Required)` | None | Up to 1 |
| T02b | `T02b_greenfield_variant_duplicate.pdf` | `Requires Human Review` | High risk: normalised vendor and invoice number match T01 | Up to 1 |
| T06 | `T06_greenfield_near_duplicate.pdf` | `Requires Human Review` | Medium risk: same vendor and amount, dates within 7 days | Up to 1 |
| T03 | `T03_riverbend_math_error.pdf` | `Requires Human Review` due to a `30.00` grand-total mismatch | None | Up to 1 |
| T04 | `T04_northside_missing_info.pdf` | `Requires Human Review` due to missing invoice number, due date and unstated tax | None | Up to 1 |
| T05 | `T05_messy_scanned_invoice.png` | `Appears Safe to Proceed (Human Verification Required)` if extraction is correct; otherwise `Requires Human Review` | None | Up to 1 |
| T07 | `T07_fake_renamed_invoice.pdf` | Rejected by file validation because it does not have a valid PDF header | Not evaluated | 0 |

*The estimated ceiling is up to six requests for six valid unique invoices, with zero required for T07 because it is rejected before extraction. This is an estimate, not a measured API request count.*

---

## 2. Actual Observed Results (Manual Streamlit Testing)

**Execution order:** `T01` → `T02b` → `T06` → `T03` → `T04` → `T05` → `T07`

| Test ID | Invoice File | Ground-Truth Information | Observed Extraction / Validation | Duplicate Result | Record / Human Decision |
|---|---|---|---|---|---|
| **T01** | `T01_greenfield_clean.pdf` | Greenfield Office Supplies Ltd; `GF-2026-101`; invoice date `2026-12-01`; due date `2026-12-31`; 3 items; subtotal `450.00`; tax `45.00`; total `495.00`. | Displayed fields and totals matched expected invoice details. Line-item sum was `450.00`. Triage: `Appears Safe to Proceed (Human Verification Required)`. | None. | **Record #1**; `2026-12-31T16:22:48+00:00`; manually edited: No; human decision: `Reviewed — Safe for Payment System`. |
| **T02b** | `T02b_greenfield_variant_duplicate.pdf` | Greenfield Office Supplies Ltd.; invoice number `gf 2026 101`; same invoice details and total as T01, but different file bytes/hash. | Triage: `Requires Human Review`. | High-risk duplicate: `vendor_invoice_number`. Normalised vendor and invoice number matched Record #1. This was not an exact file-hash match. | **Record #2**; `2026-12-31T16:25:36+00:00`; manually edited: No; human decision: `Flagged / Hold for Follow-Up`. |
| **T06** | `T06_greenfield_near_duplicate.pdf` | Greenfield Office Supplies Ltd; `GF-2026-102`; invoice date `2026-12-03`; due date `2027-01-02`; subtotal `450.00`; tax `45.00`; total `495.00`. | Triage: `Requires Human Review`. | Medium-risk near-duplicate: `near_duplicate_amount_date`. The application displayed two matches, against Records #1 and #2, because both existing records had the same normalised vendor, amount and date. | **Record #3**; `2026-12-31T16:29:54+00:00`; manually edited: No; human decision: `Flagged / Hold for Follow-Up`. |
| **T03** | `T03_riverbend_math_error.pdf` | Riverbend Print & Copy Ltd; `RB-2026-204`; subtotal `450.00`; tax `45.00`; correct total `495.00`; stated total `525.00`. | Triage: `Requires Human Review`. Displayed mismatch: expected `495.00`, stated `525.00`, difference `30.00`. | None. | **Record #4**; `2026-12-31T16:32:15+00:00`; manually edited: No; human decision: `Flagged / Hold for Follow-Up`. |
| **T04** | `T04_northside_missing_info.pdf` | Northside Maintenance Services; invoice number missing; invoice date `2026-12-10`; due date missing; tax not stated; subtotal and total `320.00`. | Triage: `Requires Human Review`. Displayed issues: missing `invoice_number`, missing `due_date`, and tax not stated. Missing information was not invented. | None. | **Record #5**; `2026-12-31T16:34:19+00:00`; manually edited: No; human decision: `Flagged / Hold for Follow-Up`. |
| **T05** | `T05_messy_scanned_invoice.png` | Oakridge Facilities Care; `OAK-2026-308`; invoice date `2026-12-12`; due date `2027-01-11`; subtotal `600.00`; tax `60.00`; total `660.00`. | Extracted vendor, invoice number, dates, totals and all three line items. Community Hall Deep Cleaning: quantity `2`, unit price `175.00`, line total `350.00`; Window & Glass Sanitizing: quantity `5`, unit price `30.00`, line total `150.00`; Eco-Safe Supply Replenishment: quantity `4`, unit price `25.00`, line total `100.00`. Line-item sum: `600.00`. Triage: `Appears Safe to Proceed (Human Verification Required)`. | None. | **Record #6**; `2026-12-31T16:37:08+00:00`; manually edited: No; human decision: `Reviewed — Safe for Payment System`. The saved reviewer note states that the original document and ground-truth reference were checked and no discrepancies were identified. |
| **T07** | `T07_fake_renamed_invoice.pdf` | Plain text disguised as a PDF; `224` bytes. | Rejected before extraction. Displayed message: `Upload rejected: This file does not appear to be a valid PDF (missing PDF header). It may be renamed or corrupted.` | Not evaluated. | No saved invoice record expected. Rejected before extraction; zero API requests required. |

### 2.1 Confirmed Invoice History Export

The following table records the exact six saved rows supplied from the running SQLite database.

| ID | Timestamp (UTC) | File | Vendor | Invoice # | Total | Triage Status | Duplicate Risk | Manually Edited | Human Decision |
|---:|---|---|---|---|---:|---|---|---|---|
| 6 | `2026-12-31T16:37:08+00:00` | `T05_messy_scanned_invoice.png` | Oakridge Facilities Care | `OAK-2026-308` | 660.0 | Appears Safe to Proceed (Human Verification Required) | None | No | Reviewed — Safe for Payment System |
| 5 | `2026-12-31T16:34:19+00:00` | `T04_northside_missing_info.pdf` | Northside Maintenance Services | — | 320.0 | Requires Human Review | None | No | Flagged / Hold for Follow-Up |
| 4 | `2026-12-31T16:32:15+00:00` | `T03_riverbend_math_error.pdf` | Riverbend Print & Copy Ltd | `RB-2026-204` | 525.0 | Requires Human Review | None | No | Flagged / Hold for Follow-Up |
| 3 | `2026-12-31T16:29:54+00:00` | `T06_greenfield_near_duplicate.pdf` | Greenfield Office Supplies Ltd | `GF-2026-102` | 495.0 | Requires Human Review | Medium | No | Flagged / Hold for Follow-Up |
| 2 | `2026-12-31T16:25:36+00:00` | `T02b_greenfield_variant_duplicate.pdf` | Greenfield Office Supplies Ltd. | `gf 2026 101` | 495.0 | Requires Human Review | High | No | Flagged / Hold for Follow-Up |
| 1 | `2026-12-31T16:22:48+00:00` | `T01_greenfield_clean.pdf` | Greenfield Office Supplies Ltd | `GF-2026-101` | 495.0 | Appears Safe to Proceed (Human Verification Required) | None | No | Reviewed — Safe for Payment System |

**Invoice History confirmation:** Six saved records are present in the supplied export. Two invoices were reviewed safe by a human, and four were held for follow-up. These are human decisions recorded by the application, not automatic payment approvals.

---

## 3. Bonus Offline Check — Exact File Duplicate (T02a)

**Test procedure:** After saving T01, upload the exact same `T01_greenfield_clean.pdf` file again.

**Expected result:**

- Detect an exact SHA-256 file-hash match.
- Display a high-risk exact-file duplicate warning referencing Record #1.
- Reuse saved extraction data rather than making another Gemini generation request.
- Avoid inserting a second invoice record.

**Actual result:** `Pending manual test`.

**Important distinction:** T02b is a different file with different file bytes. It was identified using the normalised vendor name and invoice number, not an exact file-hash match.

---

## 4. Test Environment, Caching Disclosure and API Usage

- **Application:** Local Streamlit application.
- **Database used for the supplied Invoice History export:** `verification_test.db`.
- **Configured Gemini model ID:** `gemini-helium`.
- **API key configuration:** Application displayed `Configured — model: gemini-helium` and `API key set: Yes`.
- **Maximum upload size displayed:** `10 MB`.
- **Maximum PDF pages displayed:** `5`.
- **API caching observation:** Application screens repeatedly displayed `Extraction loaded from cache (no extra API call).` Therefore, cached extraction results do not establish that each test triggered a new live API request.
- **Actual total Gemini API requests consumed:** `Pending verification through Google AI Studio usage information`.
- **Actual generation timestamps and API latency:** `Not recorded`.
- **Extraction accuracy percentage:** Not calculated or claimed.
- **T02a exact-file duplicate check:** Pending.
- **Automated offline tests:** The latest recorded full test suite contained 55 passing tests. A final rerun should be recorded separately if performed during final submission preparation.

---

## 5. Concise Overall Summary

### Observed Working Scenarios

- **T01 — Clean invoice:** Displayed fields and totals matched expected details. Saved as Record #1 and marked `Reviewed — Safe for Payment System`.
- **T02b — Variant duplicate:** Detected a high-risk normalised vendor/invoice-number duplicate against Record #1. Saved as Record #2 and held for follow-up.
- **T06 — Near duplicate:** Detected medium-risk near-duplicate matches against Records #1 and #2. Saved as Record #3 and held for follow-up.
- **T03 — Arithmetic error:** Detected the `30.00` grand-total mismatch. Saved as Record #4 and held for follow-up.
- **T04 — Missing information:** Flagged missing invoice number, due date and tax information. Saved as Record #5 and held for follow-up.
- **T05 — Messy scanned invoice:** Extracted the expected vendor, invoice number, dates, three line items and totals. The saved reviewer note records that the original invoice and ground-truth reference were compared and no discrepancies were identified. Saved as Record #6 and marked `Reviewed — Safe for Payment System`.
- **T07 — Invalid PDF:** Rejected the fake PDF before extraction because the file did not contain a valid PDF header.

### Pending / Unconfirmed Items

1. **T02a exact-hash duplicate test:** Re-upload the exact T01 file and confirm hash-based duplicate detection, reuse of saved data and prevention of another record.
2. **Actual Gemini API usage:** Check Google AI Studio usage information. Do not infer actual request totals from cached results.
3. **API latency and generation timestamps:** Not measured.

---

## 6. Final Safety Observation

SmartDocs Invoice Review is a decision-support tool. It extracts invoice information, checks arithmetic, flags missing data, identifies potential duplicates and records human decisions.

`Appears Safe to Proceed (Human Verification Required)` does not mean an invoice is automatically approved. A human clerk must inspect the original invoice, verify the extracted details and make the final decision.

The application does not automatically approve invoices or initiate payments.
