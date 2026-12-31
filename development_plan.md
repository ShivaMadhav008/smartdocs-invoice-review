# DEVELOPMENT_PLAN.md — 4–6 Hour Implementation Roadmap

**Challenge:** *The Invoice That Almost Got Paid* (SmartDocs — Associate Developer, Early Careers)
**Candidate:** Kolluri Shiva Madhav
**Submission Deadline:** Sunday, January 3, 2027, at 1:25 PM IST
**Workflow:** Gemini Task Mode (Planning/Docs) → Google Antigravity (Coding/Testing) → GitHub (Source Control/Submission)

## 1. Dependencies & One-Time Setup

### Minimal Python Dependencies (`requirements.txt`)
Keep dependencies lean so local installs and Streamlit Community Cloud deploys are fast and reliable:

```text
streamlit>=1.40.0
google-genai>=1.0.0
pydantic>=2.7.0
pymupdf>=1.24.0
pillow>=10.0.0
python-dotenv>=1.0.0
pandas>=2.2.0
pytest>=8.0.0
```

> **Notice what is NOT included:** No `pytesseract`, no `opencv-python`, no `torch`, no `langchain`, and no external database drivers. Fewer dependencies = fewer deployment failures and easier interview explanation.

### Environment & Secrets Setup
1. Create a virtual environment: `python -m venv .venv` and activate it.
2. Install packages: `pip install -r requirements.txt`.
3. Generate an API key in [Google AI Studio](https://www.google.com/search?q=https%3A%2F%2Faistudio.google.com%2F) (remember: separate from your consumer Gemini AI Plus subscription).
4. Add `GEMINI_API_KEY=...` to a local `.env` file (never commit `.env` to GitHub).
5. Confirm your chosen model's free-tier `RPM`/`RPD` limits in AI Studio before running batch tests.

## 2. Time-Allocated Milestones (Target: 5 Hours Active Work)

| Phase | Time Budget | Goal | Key Output / Done Criterion |
| --- | --- | --- | --- |
| **Phase 1: Repo & Skeleton** | 0:00 – 0:30 (30 min) | Initialize GitHub repo, folder structure, `.gitignore`, `.env.example`, `requirements.txt`, `config.py`, `schemas.py`. | Clean repo structure committed; Pydantic models import without errors. |
| **Phase 2: Pure Python Core (DB, Validation, Duplicates)** | 0:30 – 1:45 (75 min) | Build `db.py`, `validator.py`, `duplicate_checker.py`, and `tests/test_validator.py` + `tests/test_duplicates.py`. | `pytest` passes offline with 100% deterministic math, date, missing-field, and duplicate logic before touching any AI API. |
| **Phase 3: Document Preview & AI Extraction** | 1:45 – 2:45 (60 min) | Build `preview.py` (file check, SHA-256 hash, PyMuPDF PNG rendering) and `extractor.py` (Gemini API multimodal call + Pydantic structured output + `429`/error handling). | Successfully extracts JSON from one clean synthetic PDF and one PNG scan. |
| **Phase 4: Streamlit Review UI** | 2:45 – 4:00 (75 min) | Build `app.py`: upload tab, side-by-side preview + editable extracted fields, itemized warning badges, human decision buttons (with mandatory non-auto-approval wording), and history tab. | End-to-end flow works smoothly from upload → review → edit/re-validate → save human decision in SQLite. |
| **Phase 5: Synthetic Test Invoices & Verification Log** | 4:00 – 4:45 (45 min) | Generate 5–6 realistic synthetic invoices (including a rotated/blurry scan, math error, missing fields, exact & near duplicate), run all through the app, and fill `VERIFICATION_LOG.md`. | Every test case has real recorded output, screenshots, and honest notes on any AI misreads. |
| **Phase 6: README, Deploy, Video & Submission Polish** | 4:45 – 5:45 (60 min) | Deploy to Streamlit Community Cloud (or verify local backup), record 3–5 min demo video, finalize `README.md` with exact SmartDocs section structure, export AI conversation transcripts, double-check no secrets leaked. | All 6 mandatory submission items verified and ready well before Jan 3, 2027, 1:25 PM IST. |

## 3. Suggested Daily Pacing (Before Sunday, Jan 3, 2027)

- **Friday, Jan 1, 2027:** Complete Phases 1–4 (core app working locally end-to-end).
- **Saturday, Jan 2, 2027:** Complete Phase 5–6 (test invoices, verification log, README, Streamlit Cloud deployment, 3–5 min demo video, transcript exports).
- **Sunday morning, Jan 3, 2027 (before 12:00 PM IST):** Final link checks (open live URL & GitHub repo in incognito), verify README headings match SmartDocs template, submit early with a 1+ hour buffer before the **1:25 PM IST** deadline.

## 4. Testing Strategy

1. **Test deterministic logic first:** Run `pytest -v` after Phase 2 and after any change to `validator.py` or `duplicate_checker.py`.
2. **Test the "edit & re-validate" loop:** Confirm that when a clerk corrects an AI-misread number in the UI and clicks re-validate, the triage badge updates accurately before saving.
3. **Conserve free-tier API calls:** Only call the Gemini API when the user explicitly clicks **"Extract Invoice"** (never on every Streamlit widget rerun!). Cache extraction results in `st.session_state` keyed by file hash.
4. **Test failure paths:** Temporarily test with an invalid API key or unsupported file to ensure a graceful error banner appears instead of a crash.

## 5. Deployment Strategy (Free Hosting + Backup)

- **Primary Host:** **Streamlit Community Cloud** (free tier for public GitHub repos).
  - Add `GEMINI_API_KEY` in the app's **Settings → Secrets** panel (TOML format: `GEMINI_API_KEY = "..."`).
  - Document in `README.md` that the free app sleeps after 12 hours of inactivity and that SQLite storage is ephemeral on Community Cloud.
  - Include a lightweight "Load Sample Demo History" button in the sidebar (using `seed_data.py`) so reviewers can immediately test duplicate detection even after a cold restart.
- **Backup Plan:** Record a crisp **3–5 minute Loom/OBS screen recording** walking through all 5 synthetic invoices, duplicate detection, math validation, human override, and a quick code walkthrough. Upload as unlisted YouTube or Google Drive link and include it in the README even if deployment succeeds.

## 6. Final Submission Audit Checklist

- [ ] **GitHub repo** is public (or accessible), has clean commit history, zero API keys (`.env` not committed), and no real personal data.
- [ ] **README.md** follows exact required structure:
  - Challenge name and your name
  - The problem, in your words
  - Questions I asked and questions I'd still ask
  - Assumptions I made
  - What I built and how to run it
  - How I checked it works
  - How I used AI tools
  - What I'd do next with more time
  - Demo video link (3–5 minutes)
- [ ] **Live app link** tested in an incognito browser (plus working **demo video link**).
- [ ] **Questions & Assumptions document** committed in repo.
- [ ] **Verification log** with ≥5 synthetic invoices (including messy scan + honest errors).
- [ ] **AI conversation transcripts** saved/exported (Gemini planning + Antigravity coding) as share links or markdown files in `docs/ai_transcripts/`.
- [ ] **Interview readiness:** You can personally explain `validator.py`, `duplicate_checker.py`, Pydantic schema extraction, why you dropped Tesseract OCR, and why AI cannot be trusted to do payment math or auto-approval in a 10-minute review.
