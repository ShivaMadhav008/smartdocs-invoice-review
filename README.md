# SmartDocs Invoice Review

**Challenge:** *The Invoice That Almost Got Paid*
**Candidate:** Kolluri Shiva Madhav

---

## 1. The Problem, in My Own Words

A city council's accounts team receives hundreds of supplier invoices each week as digital PDFs and scanned images. Retyping those details manually into a payment system is slow and error-prone: a single typo can hide an overcharged total, miss a required invoice number, or allow a duplicate bill to be paid twice.

This prototype is a **decision-support tool, not an auto-payment system**. It uses AI to read invoice details into structured fields, applies predictable Python rules to check arithmetic, dates, missing information, and potential duplicates, and places the original document beside editable fields so a **human accounts clerk always makes the final decision**. Nothing in this application ever approves or initiates a payment automatically.

---

## 2. Questions I Asked and Questions I'd Still Ask

Full stakeholder discovery notes are documented in [questions_and_assumptions.md](questions_and_assumptions.md).

**Questions documented for discovery (before building for production):**
- What file formats, page counts, and scan quality do you actually receive (e.g., phone photos, multi-page packs, handwritten notes)?
- How does your accounts team strictly define a duplicate (exact vendor + invoice number vs. recurring monthly retainers, credit notes, or revised invoices)?
- Which tax rules, currencies, and rounding tolerances apply (single vs. mixed currency, tax-inclusive vs. tax-exclusive pricing)?
- What data privacy, residency, and retention rules apply before sending supplier invoices to any external cloud AI API?
- Which fields are mandatory before an invoice can enter your payment system (e.g., PO number, tax ID, cost center)?
- Who is allowed to override flagged warnings, and what approval thresholds or audit trail rules apply?
- What peak weekly/monthly invoice volume and turnaround time are expected?
- Do you maintain an authoritative vendor master list or PO system we can match against?

**Questions I'd still ask on the next call (still unanswered):**
- Are there recurring seasonal patterns (e.g., utilities, construction contracts) where credit notes or partial payments are common?
- What exact CSV/JSON/API format does the council's legacy payment system expect?
- How do clerks currently handle legitimate repeat bills with the same vendor and exact amount (e.g., weekly cleaning services)?

*No customer answers have been assumed or invented during this assignment.*

---

## 3. Assumptions I Made

The full list of assumptions and trade-offs is in [questions_and_assumptions.md](questions_and_assumptions.md). In summary:

**Confirmed assignment principles:**
- A human clerk always makes the final review decision; zero auto-approval or auto-payment.
- No real city council or supplier personal/banking data is processed.

**Prototype assumptions (MVP scope):**
- **Tax-exclusive invoices with `0.02` rounding tolerance** (`subtotal + tax_amount = grand_total` using Python `Decimal`). Tax-inclusive bills or invoices with shipping/discounts will flag safely for human review.
- **Short English invoices (1–5 PDF pages)**, uploaded one at a time in PDF, PNG, JPG, or JPEG format (max 10 MB; warning above 3 PDF pages).
- **Required core fields:** `vendor_name`, `invoice_number`, `invoice_date`, `grand_total`, and at least one valid line item. Missing `due_date` triggers a warning, and missing `tax_amount` triggers `Requires Human Review` (*"Tax not stated — please confirm if tax-exempt or zero-rated."*).
- **Three-layer duplicate rule:** (1) exact file SHA-256 match (**High risk**), (2) normalized `vendor_name` + normalized `invoice_number` (**High risk**), and (3) normalized `vendor_name` + grand total within `0.02` + invoice date within 7 days (**Medium risk**).
- **Single-user local / demo deployment with no login screen**, backed by local SQLite.

---

## 4. What I Built and How to Run It

### Technology Stack (verified from repository source)
- **Python 3.12** (compatible with Python 3.11/3.12)
- **Streamlit** — clean two-tab clerk UI (**Review Invoice** and **Invoice History**)
- **Google Gemini API (`google-genai`)** — multimodal invoice extraction into structured JSON
- **PyMuPDF (`pymupdf`)** — PDF validation, page counting, and ~150 DPI page previews
- **Pillow (`PIL`)** — image integrity checks (`verify()`), EXIF orientation normalization, and PNG previews
- **Pydantic** — separate raw AI output (`ExtractedInvoiceRaw`) and validated application models (`ExtractedInvoice`, `LineItem`, `DuplicateMatch`, `ValidationResult`)
- **SQLite (`sqlite3`)** — parameterized local database storing `original_ai_json` separately from `final_json`
- **Python `decimal.Decimal`** — exact deterministic financial arithmetic
- **pytest** — offline automated unit tests

### Local Setup (Windows PowerShell)

```powershell
cd "$HOME\OneDrive\Desktop\SmartDocs-Invoice-Challenge"

python -m venv .venv

.\.venv\Scripts\Activate.ps1

pip install -r requirements.txt

streamlit run app.py
```

### Run Offline Automated Tests

```powershell
pytest -v
```

### API & Configuration Setup

Create an API key in [Google AI Studio](https://aistudio.google.com/) (a consumer Gemini AI Plus subscription does **not** include Gemini API quota).

**Local development (`.env`):**
1. Copy `.env.example` to `.env` (never commit `.env` — it is ignored by `.gitignore`).
2. Set your own `GEMINI_API_KEY` and verified `GEMINI_MODEL` inside `.env`.
3. Never hardcode API keys in source code or place real credentials in `.env.example`.

**Streamlit Community Cloud (`st.secrets`):**
Confirmed in [config.py](config.py): `_get_setting()` checks environment variables first and falls back to `streamlit.secrets.get(key)`. In your deployed app's **Settings → Secrets** panel (TOML format), set:

```toml
GEMINI_API_KEY = "your_google_ai_studio_api_key_here"
GEMINI_MODEL = "your_verified_gemini_model_id_here"
```

Optional settings also supported by `config.py` (with defaults): `DATABASE_PATH` (`invoices.db`), `MAX_FILE_SIZE_MB` (`10`), `MAX_PDF_PAGES` (`5`), `PDF_PAGE_WARNING_THRESHOLD` (`3`), `ROUNDING_TOLERANCE` (`0.02`), and `NEAR_DUPLICATE_DAYS` (`7`).

*Even without Gemini credentials configured, the app stays usable for exploring saved history and loading synthetic demo records from the sidebar.*

### Key Technical Design Decisions

1. **Gemini handles extraction only** (`extractor.py`) — reads PDFs/images into simple `Optional[str]` / `Optional[float]` JSON via `ExtractedInvoiceRaw`, instructs the model never to invent missing values, treats uploaded text as untrusted data (prompt-injection awareness), and disables SDK retries with `types.HttpRetryOptions(attempts=1)`.
2. **Pure Python handles validation** (`validator.py`) — parses strict `YYYY-MM-DD` dates, rejects non-finite values (`NaN`, `Infinity`), enforces non-negative numbers, checks required fields, and applies the conservative missing-tax policy.
3. **Python `Decimal` handles financial math** (`validator.py`) — checks `quantity × unit_price == line_total`, `sum(line_totals) == subtotal`, and `subtotal + tax_amount == grand_total` within `0.02` tolerance, avoiding floating-point rounding bugs.
4. **Duplicate detection checks stored SQLite records** (`duplicate_checker.py`, `db.py`) — checks exact SHA-256 hash (reusing saved fields instead of re-calling Gemini), normalized vendor + invoice number, and 7-day near-duplicates (same vendor, amount within `0.02`).
5. **Human clerk makes the final decision** (`app.py`, `db.py`) — supports side-by-side editing, requires **Re-validate Edits** (re-running *both* validation and duplicate checks with `exclude_id`) before saving, preserves immutable `original_ai_json` alongside `final_json`, and requires a reviewer note when overriding a flagged invoice as safe.

**Why extraction is separated from validation:** LLMs are strong at reading messy layouts and scans, but they can hallucinate arithmetic or skip rules. Separating probabilistic extraction from deterministic Python validation makes every math check exact, explainable, and unit-testable offline.

**Why Tesseract OCR was excluded:** Per [architecture.md](architecture.md), running `pytesseract` requires installing a separate OS-level C++ binary (`tesseract-ocr`), which complicates Windows setup and cloud deployment and struggles with skewed/table-heavy scans. Sending documents directly to Gemini multimodally keeps a single lean extraction path. *(No local OCR benchmark was conducted in this prototype.)*

---

## 5. How I Checked It Works

Detailed evidence is recorded in [verification_log.md](verification_log.md), and expected values for every synthetic invoice are documented in [sample_invoices/ground_truth.md](sample_invoices/ground_truth.md).

### Manual Synthetic Invoice Tests (`verification_test.db`)

| Test | Scenario | Observed Result |
| --- | --- | --- |
| **T01** | Clean invoice | Extracted details and totals matched; Record #1 reviewed safe |
| **T02b** | Variant duplicate | High-risk vendor/invoice-number duplicate; Record #2 held |
| **T06** | Near duplicate | Medium-risk near-duplicate detection (matched Records #1 and #2); Record #3 held |
| **T03** | Arithmetic error | `$30` (`30.00`) grand-total mismatch detected; Record #4 held |
| **T04** | Missing information | Missing invoice number, due date, and unstated tax flagged; Record #5 held |
| **T05** | Messy scanned invoice | Three line items and totals verified against original and ground truth; Record #6 reviewed safe |
| **T07** | Invalid PDF | Fake renamed PDF (`224` bytes) rejected before extraction |

**Important disclosures:**
- `T05` individual line-item descriptions, quantities, unit prices, and totals were confirmed through the saved manual review and reviewer note recorded in `verification_log.md`.
- `T02a` (re-uploading the exact same `T01` file bytes to test the SHA-256 cache/duplicate shortcut) remains **pending**.
- During manual testing, application screens repeatedly displayed `Extraction loaded from cache (no extra API call).` Therefore, **do not assume all seven tests triggered new live Gemini API requests**.
- Actual total Gemini API requests consumed remain **pending verification** via the Google AI Studio usage dashboard.

### Automated Offline Tests

Fresh Phase 6 execution of `pytest -v` (zero Gemini API calls, temporary databases via `tmp_path`):
- **Result:** `55 passed in 4.79s` (0 failed, 0 skipped, 0 errors; exit code `0`).
- Covers `tests/test_db.py`, `tests/test_duplicates.py`, `tests/test_extractor.py`, `tests/test_preview.py`, `tests/test_sample_generator.py`, `tests/test_seed.py`, and `tests/test_validator.py`.

---

## 6. How I Used AI Tools

- **Gemini Task Mode:** Initial planning, requirements breakdown, stakeholder questions/assumptions, architecture review, and drafting the five planning documents.
- **Google Antigravity:** Code implementation across Phases 1–4, synthetic invoice generation (Phase 5), debugging, automated offline test writing and execution, code review, and secret/hygiene checks.

**Key engineering safeguards applied:**
- Strict `.env.example` placeholder hygiene and `.gitignore` protection for `.env` and `*.db` files.
- Explicit Gemini SDK retry control using `types.HttpRetryOptions(attempts=1)` (overriding the SDK default of 5 attempts).
- SHA-256 exact-file duplicate detection and session-state extraction caching to avoid wasted API calls.
- Exact `Decimal` financial validation separate from AI extraction.
- Manual human verification of extracted invoice details and UI behavior.

AI tools sped up drafting and implementation, but generated code, tests, and invoice outputs were reviewed and verified directly rather than assumed correct.

---

## 7. What I'd Improve With More Time

*(Future improvements — **not** implemented in this prototype)*
- Production-grade persistent database (e.g., PostgreSQL / managed cloud DB) and encrypted file storage.
- User authentication, role-based access control, and multi-stage approval thresholds.
- Stronger immutable audit trail capturing per-field edit diffs, user identities, and export logs.
- Support for more invoice formats, multi-currency rules, tax-inclusive pricing, discounts, and shipping lines.
- Expanded automated and real-world (properly authorized) document test coverage, including PO three-way matching.
- Monitoring, structured logging, and operational cost/quota alerts.

---

## 8. Known Limitations

This is a **hiring-assignment prototype, not production-ready software**.

- **Local SQLite persistence:** Intended for local prototype use. Official Streamlit docs note that [Community Cloud does not guarantee persistence of local file storage](https://docs.streamlit.io/develop/concepts/connections/connecting-to-data), so SQLite records can reset on reboot or redeploy.
- **App hibernation:** Under official [Streamlit Community Cloud app management docs](https://docs.streamlit.io/deploy/streamlit-community-cloud/manage-your-app), apps with no traffic for 12 hours go to sleep and show a wake button to visitors; in-memory session state and caches reset when sleeping.
- **Scope assumptions:** Designed for English, tax-exclusive, short invoices (1–5 PDF pages); shipping/discounts and tax-inclusive invoices are not modeled and will flag safely for human review.
- **Synthetic data only:** All sample invoices are fictional; real council invoices must **not** be sent to a free-tier external AI API (paid/enterprise zero-training terms or self-hosted options are required for real data).
- **API quotas:** Gemini API usage is subject to account/model rate limits (`RPM`, `TPM`, `RPD`).
- **Pending verification items:** `T02a` exact-file duplicate re-upload test, actual Gemini API request totals, and API latency/timestamps have not yet been measured or confirmed.

---

## 9. Live Application

[Open SmartDocs Invoice Review](https://smartdocs-invoice-review.streamlit.app/)

---

## 10. Demo Video

[Watch the SmartDocs Invoice Review Demonstration](https://drive.google.com/file/d/1-pseNg8dCdmz8oePIwOT2RfoG7FU2Mjt/view?usp=drive_link)
