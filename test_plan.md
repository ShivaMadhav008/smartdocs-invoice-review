# TEST_PLAN.md — Synthetic Invoice Test Matrix & Verification Approach

**Challenge:** *The Invoice That Almost Got Paid* (SmartDocs — Associate Developer, Early Careers)
**Candidate:** Kolluri Shiva Madhav

> **Integrity Rule:** This document defines **planned test scenarios and expected outcomes** only. Do **not** record actual pass/fail results until you run the implemented app against real synthetic invoice files and manually inspect each output.

## 1. Test Strategy (Two Layers)

1. **Automated Unit Tests (`pytest`):** Fast, offline tests for pure Python logic (`validator.py` and `duplicate_checker.py`) covering exact math, floating-point rounding tolerances, missing fields, date ordering, normalization edge cases, and duplicate rules—no Gemini API calls required.
2. **End-to-End Manual Verification Log (5+ Synthetic Invoices):** Upload realistic synthetic PDFs and images through the running Streamlit app, compare extracted values character-by-character against the source document, record what the app got **right** and **wrong**, and capture screenshots for the README / demo video.

## 2. Planned Synthetic Invoice Scenarios

All test files will be created as **100% synthetic** documents (fictional city council supplier names, fake invoice numbers, no real personal or bank details).

| Test ID | Scenario Name | Format / Condition | Deliberate Defect / Edge Case | Expected Triage Status | Expected Flags / Behavior |
| --- | --- | --- | --- | --- | --- |
| **T-01** | **Clean Digital Invoice (Baseline)** | Digital PDF, 1 page, clean typography | None. All fields present: vendor (`Greenfield Office Supplies Ltd`), invoice # (`GF-2026-101`), dates valid, 3 line items, exact subtotal, 10% tax, exact grand total. | `Appears Safe to Proceed (Human Verification Required)` | Zero validation errors, zero duplicate warnings. Human clerk must still click to confirm review. |
| **T-02** | **Duplicate Invoice (Exact + Variant)** | Digital PDF re-upload (`T-02a`: identical file) **and** slight re-export / different spacing (`T-02b`: `"gf 2026 101"` for `"Greenfield Office Supplies Ltd."`) | Matches previously saved `T-01` record. | `Requires Human Review` | `T-02a` triggers **Exact File Hash Duplicate (High Risk)**. `T-02b` triggers **Vendor + Invoice Number Duplicate (High Risk)** after normalization. |
| **T-03** | **Incorrect Total / Math Error** | Digital PDF, 1 page | Line items sum to `450.00`, tax is `45.00`, so true total is `495.00` — but invoice states `grand_total = 525.00` (overcharged by `30.00`). | `Requires Human Review` | Deterministic validator flags exact arithmetic mismatch: `Expected grand total 495.00 (450.00 + 45.00), invoice states 525.00 (difference: +30.00)`. |
| **T-04** | **Missing Required Information** | Digital PDF or PNG | Omits `invoice_number` and `due_date` (and optionally leaves `tax_amount` blank). | `Requires Human Review` | Missing-field check flags `Missing required field: invoice_number` and warning `Missing due_date`. App does **not** crash or invent a fake invoice number. |
| **T-05** | **Poor-Quality Scanned Invoice (Messy)** | Low-res PNG/JPG (rotated ~3–5°, slight blur/shadow, noisy paper background, uneven alignment) | Simulated phone photo / old scanner output. May contain slightly ambiguous digits (e.g., `8` vs `3`, `0` vs `O`, or blurred decimal point). | `Requires Human Review` (if any field/math fails or uncertain) **OR** manually flagged | App extracts best-effort text via Gemini multimodal input without crashing. Verification log explicitly records **any character/digit misreads** and confirms the human edit + re-validation flow catches them. |
| **T-06** *(Bonus)* | **Potential Near-Duplicate (Same Amount & Vendor)** | Digital PDF | Same vendor (`Greenfield Office Supplies Ltd`), same grand total as `T-01`, date 2 days later, **different** invoice number (`GF-2026-102`). | `Requires Human Review` | Triggers **Potential Duplicate Warning (Medium Risk)**: same vendor, same total, and invoice date within 7 days. Clerk must decide whether it is a legitimate repeat order or a re-issued duplicate. |
| **T-07** *(Bonus)* | **Invalid File / API Error Resilience** | `.txt` file renamed or oversized upload (>10 MB), or simulated `429` / missing API key | Tests error handling paths. | N/A (Rejected / Error Banner) | Clean, friendly error message shown in UI; no Python traceback dumped; existing SQLite records unaffected. |

## 3. Additional Unit Test Cases (`pytest`)

- `test_validator.py`:
  - Rounding tolerance boundary (`0.01` diff passes, `0.05` diff fails).
  - Negative quantity or negative unit price flagged (except if explicitly documented as credit note out-of-scope).
  - `due_date < invoice_date` flagged as illogical date order.
  - Empty `line_items` list flagged as missing line items.
  - Line item math mismatch (`qty * unit_price != line_total`) caught even when grand total happens to match.
- `test_duplicates.py`:
  - Normalization collapses `"ABC  Ltd."`, `"abc ltd"`, and `"ABC-LTD"` consistently.
  - Normalization strips dashes/spaces in invoice numbers (`"INV-0042"` == `"inv 0042"`).
  - Different vendor + same invoice number does **not** falsely trigger a vendor+invoice duplicate.
  - Same vendor + same amount + 45 days apart does **not** trigger the 7-day near-duplicate warning.

## 4. Verification Log Template (Fill After Running the App)

Copy this table into your final `VERIFICATION_LOG.md` (and summarize in `README.md`) once testing is complete:

| Test ID | File Name | Expected Status | Actual Status | What AI Got Right | What App/AI Got Wrong | How I Verified & Fixed |
| --- | --- | --- | --- | --- | --- | --- |
| T-01 | `[to be filled]` | Appears Safe | `[actual]` | `[fields matched]` | `[none / minor diffs]` | `[side-by-side manual check]` |
| T-02 | `[to be filled]` | Requires Review | `[actual]` | `[...]` | `[...]` | `[...]` |
| T-03 | `[to be filled]` | Requires Review | `[actual]` | `[...]` | `[...]` | `[...]` |
| T-04 | `[to be filled]` | Requires Review | `[actual]` | `[...]` | `[...]` | `[...]` |
| T-05 | `[to be filled]` | Requires Review | `[actual]` | `[...]` | `[...]` | `[...]` |

## 5. Honest Failure Documentation Checklist
SmartDocs explicitly rewards **honest communication** (Criterion 4). In the final submission, make sure to document:
- Any exact digit or vendor-name misread on the messy scan (`T-05`).
- Why the app caught (or failed to catch) it via deterministic math validation.
- One edge case you noticed that you did not have time to fix (placed in "Known Limitations").
