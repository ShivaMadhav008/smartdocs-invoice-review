"""Application configuration and safe environment/secret loading.

Why this file exists:
- Keeps all limits, file rules, tolerances, and paths in one place.
- Reads secrets safely from environment variables (`.env` locally) or
  Streamlit Community Cloud secrets (`st.secrets`), without ever crashing
  when credentials are missing or printing secret values.
- Does NOT import Streamlit at module level, so pure Python modules and
  `pytest` tests can import `config.py` offline.
"""

from __future__ import annotations

import os
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Optional

try:
    from dotenv import load_dotenv
except ImportError:  # Allows importing config before dependencies are installed
    load_dotenv = None  # type: ignore[assignment]

# ------------------------------------------------------------------------------
# Project paths
# ------------------------------------------------------------------------------
PROJECT_ROOT: Path = Path(__file__).resolve().parent

if load_dotenv is not None:
    # Load local `.env` if present. Real environment variables always win
    # because `override=False`.
    load_dotenv(dotenv_path=PROJECT_ROOT / ".env", override=False)

# Placeholder values from `.env.example` should be treated as "not configured"
_PLACEHOLDER_VALUES: frozenset[str] = frozenset(
    {
        "",
        "your_google_ai_studio_api_key_here",
        "your_verified_gemini_model_id_here",
        "your_key_here",
    }
)


def _get_setting(key: str, default: Optional[str] = None) -> Optional[str]:
    """Read a setting from environment variables first, then Streamlit secrets.

    Never raises if `.streamlit/secrets.toml` is missing locally.
    """
    env_value = os.getenv(key)
    if env_value is not None and env_value.strip() != "":
        return env_value.strip()

    try:
        import streamlit as st  # Imported lazily to keep tests lightweight

        secret_value = st.secrets.get(key)
        if secret_value is not None and str(secret_value).strip() != "":
            return str(secret_value).strip()
    except Exception:
        # Streamlit may not be installed, or secrets.toml may not exist locally.
        # In both cases, fall back cleanly to the provided default.
        pass

    return default


def _get_int_setting(key: str, default: int) -> int:
    """Parse an integer setting safely, falling back to `default` if invalid."""
    raw = _get_setting(key)
    if raw is None:
        return default
    try:
        value = int(raw)
        return value if value > 0 else default
    except ValueError:
        return default


def _get_decimal_setting(key: str, default: str) -> Decimal:
    """Parse a non-negative Decimal setting safely."""
    raw = _get_setting(key, default)
    try:
        value = Decimal(str(raw))
        return value if value >= Decimal("0") else Decimal(default)
    except (InvalidOperation, ValueError, TypeError):
        return Decimal(default)


def _is_configured_value(value: Optional[str]) -> bool:
    """Return True only when a setting exists and is not an example placeholder."""
    if value is None:
        return False
    return value.strip().lower() not in _PLACEHOLDER_VALUES


# ------------------------------------------------------------------------------
# Upload, PDF & validation rules (single source of truth)
# ------------------------------------------------------------------------------
ALLOWED_EXTENSIONS: tuple[str, ...] = (".pdf", ".png", ".jpg", ".jpeg")

ALLOWED_MIME_TYPES: dict[str, str] = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}

MAX_FILE_SIZE_MB: int = _get_int_setting("MAX_FILE_SIZE_MB", 10)
MAX_FILE_SIZE_BYTES: int = MAX_FILE_SIZE_MB * 1024 * 1024

MAX_PDF_PAGES: int = _get_int_setting("MAX_PDF_PAGES", 5)
PDF_PAGE_WARNING_THRESHOLD: int = _get_int_setting("PDF_PAGE_WARNING_THRESHOLD", 3)

ROUNDING_TOLERANCE: Decimal = _get_decimal_setting("ROUNDING_TOLERANCE", "0.02")
NEAR_DUPLICATE_DAYS: int = _get_int_setting("NEAR_DUPLICATE_DAYS", 7)

# Required core fields for deterministic validation (per Assumption A3)
REQUIRED_FIELDS: tuple[str, ...] = (
    "vendor_name",
    "invoice_number",
    "invoice_date",
    "grand_total",
)

# Standardized user-facing messages
MISSING_TAX_MESSAGE: str = (
    "Tax not stated — please confirm if tax-exempt or zero-rated."
)
TRIAGE_SAFE_LABEL: str = "Appears Safe to Proceed (Human Verification Required)"
TRIAGE_REVIEW_LABEL: str = "Requires Human Review"

# ------------------------------------------------------------------------------
# Database location
# ------------------------------------------------------------------------------
_raw_db_path = _get_setting("DATABASE_PATH", "invoices.db") or "invoices.db"
_db_path_obj = Path(_raw_db_path)
DATABASE_PATH: Path = (
    _db_path_obj if _db_path_obj.is_absolute() else PROJECT_ROOT / _db_path_obj
)

# ------------------------------------------------------------------------------
# Gemini API configuration helpers (never log or display raw key values)
# ------------------------------------------------------------------------------
def get_gemini_api_key() -> Optional[str]:
    """Return the configured Gemini API key, or None if missing/placeholder."""
    key = _get_setting("GEMINI_API_KEY")
    return key if _is_configured_value(key) else None


def get_gemini_model() -> Optional[str]:
    """Return the configured Gemini model ID, or None if missing/placeholder.

    No unverified model ID is hardcoded here. Set `GEMINI_MODEL` in `.env`
    or Streamlit secrets after checking available models in Google AI Studio.
    """
    model = _get_setting("GEMINI_MODEL")
    return model if _is_configured_value(model) else None


def is_gemini_configured() -> bool:
    """Return True only when both API key and model ID are configured."""
    return get_gemini_api_key() is not None and get_gemini_model() is not None


def get_configuration_status() -> dict[str, object]:
    """Return a safe, secret-free summary of the current app configuration.

    Safe to display in diagnostics or debug panels because it never includes
    the actual `GEMINI_API_KEY` value.
    """
    return {
        "gemini_api_key_set": get_gemini_api_key() is not None,
        "gemini_model": get_gemini_model() or "NOT SET",
        "gemini_ready": is_gemini_configured(),
        "database_path": str(DATABASE_PATH),
        "max_file_size_mb": MAX_FILE_SIZE_MB,
        "max_pdf_pages": MAX_PDF_PAGES,
        "pdf_page_warning_threshold": PDF_PAGE_WARNING_THRESHOLD,
        "rounding_tolerance": str(ROUNDING_TOLERANCE),
        "near_duplicate_days": NEAR_DUPLICATE_DAYS,
    }
