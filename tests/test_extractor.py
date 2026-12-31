"""Offline unit tests for Gemini invoice extraction (`extractor.py`).

The Google GenAI client is completely mocked in every test so NO real Gemini
API calls or quota usage ever happen during automated testing.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from google.genai import errors as genai_errors

import config
import extractor
from schemas import ExtractedInvoiceRaw


def _patch_configured_gemini(
    monkeypatch: pytest.MonkeyPatch,
    api_key: str | None = "test-placeholder-key-not-real",
    model_id: str | None = "test-model-placeholder",
) -> None:
    monkeypatch.setattr(config, "get_gemini_api_key", lambda: api_key)
    monkeypatch.setattr(config, "get_gemini_model", lambda: model_id)


def _mock_client_returning(
    monkeypatch: pytest.MonkeyPatch,
    text: str | None = None,
    side_effect: Exception | None = None,
) -> MagicMock:
    mock_client = MagicMock()
    if side_effect is not None:
        mock_client.models.generate_content.side_effect = side_effect
    else:
        mock_client.models.generate_content.return_value = SimpleNamespace(text=text)
    monkeypatch.setattr(extractor, "_build_client", lambda _key: mock_client)
    return mock_client


def test_successful_structured_extraction(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_configured_gemini(monkeypatch)
    payload = {
        "vendor_name": "Greenfield Office Supplies Ltd",
        "invoice_number": "GF-2026-101",
        "invoice_date": "2026-12-01",
        "due_date": "2026-12-31",
        "currency": "USD",
        "line_items": [
            {
                "description": "Copy paper",
                "quantity": 5.0,
                "unit_price": 40.0,
                "line_total": 200.0,
            }
        ],
        "subtotal": 200.0,
        "tax_amount": 20.0,
        "grand_total": 220.0,
    }
    mock_client = _mock_client_returning(monkeypatch, text=json.dumps(payload))

    result = extractor.extract_invoice_data(b"%PDF-1.4 fake bytes", "application/pdf")

    assert isinstance(result, ExtractedInvoiceRaw)
    assert result.vendor_name == "Greenfield Office Supplies Ltd"
    assert result.invoice_number == "GF-2026-101"
    assert result.grand_total == 220.0
    assert len(result.line_items) == 1

    # Confirm exactly ONE request was made with structured JSON schema config.
    assert mock_client.models.generate_content.call_count == 1
    call_kwargs = mock_client.models.generate_content.call_args.kwargs
    assert call_kwargs["model"] == "test-model-placeholder"
    assert call_kwargs["config"].response_mime_type == "application/json"
    assert call_kwargs["config"].response_schema is ExtractedInvoiceRaw
    assert "untrusted data" in call_kwargs["config"].system_instruction.lower()


def test_missing_api_key_raises_friendly_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_configured_gemini(monkeypatch, api_key=None)
    mock_build = MagicMock()
    monkeypatch.setattr(extractor, "_build_client", mock_build)

    with pytest.raises(extractor.ExtractionError, match="GEMINI_API_KEY"):
        extractor.extract_invoice_data(b"%PDF-1.4", "application/pdf")

    mock_build.assert_not_called()


def test_missing_model_config_raises_friendly_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_configured_gemini(monkeypatch, model_id=None)
    mock_build = MagicMock()
    monkeypatch.setattr(extractor, "_build_client", mock_build)

    with pytest.raises(extractor.ExtractionError, match="GEMINI_MODEL"):
        extractor.extract_invoice_data(b"%PDF-1.4", "application/pdf")

    mock_build.assert_not_called()


def test_empty_model_response_raises_extraction_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_configured_gemini(monkeypatch)
    _mock_client_returning(monkeypatch, text="   ")

    with pytest.raises(extractor.ExtractionError, match="empty response"):
        extractor.extract_invoice_data(b"%PDF-1.4", "application/pdf")


def test_malformed_json_response_raises_extraction_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_configured_gemini(monkeypatch)
    _mock_client_returning(monkeypatch, text="{not valid json")

    with pytest.raises(extractor.ExtractionError, match="malformed JSON"):
        extractor.extract_invoice_data(b"%PDF-1.4", "application/pdf")


def test_pydantic_validation_failure_raises_extraction_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_configured_gemini(monkeypatch)
    # `grand_total` is a non-numeric string where `Optional[float]` is required.
    bad_schema_payload = {"vendor_name": "Acme", "grand_total": "not-a-float"}
    _mock_client_returning(monkeypatch, text=json.dumps(bad_schema_payload))

    with pytest.raises(extractor.ExtractionError, match="expected invoice schema"):
        extractor.extract_invoice_data(b"%PDF-1.4", "application/pdf")


def test_http_429_quota_error_no_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_configured_gemini(monkeypatch)
    api_err = genai_errors.APIError(
        429,
        {"error": {"message": "RESOURCE_EXHAUSTED", "status": "RESOURCE_EXHAUSTED"}},
    )
    mock_client = _mock_client_returning(monkeypatch, side_effect=api_err)

    with pytest.raises(extractor.ExtractionError, match="429|quota"):
        extractor.extract_invoice_data(b"%PDF-1.4", "application/pdf")

    # Critical: no automatic retry that burns quota.
    assert mock_client.models.generate_content.call_count == 1


def test_http_403_permission_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_configured_gemini(monkeypatch)
    api_err = genai_errors.APIError(
        403,
        {"error": {"message": "PERMISSION_DENIED", "status": "PERMISSION_DENIED"}},
    )
    _mock_client_returning(monkeypatch, side_effect=api_err)

    with pytest.raises(extractor.ExtractionError, match="403|permission"):
        extractor.extract_invoice_data(b"%PDF-1.4", "application/pdf")


def test_http_404_model_error(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_configured_gemini(monkeypatch, model_id="nonexistent-model")
    api_err = genai_errors.APIError(
        404,
        {"error": {"message": "Model not found", "status": "NOT_FOUND"}},
    )
    _mock_client_returning(monkeypatch, side_effect=api_err)

    with pytest.raises(extractor.ExtractionError, match="404|nonexistent-model"):
        extractor.extract_invoice_data(b"%PDF-1.4", "application/pdf")


def test_network_timeout_and_connection_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_configured_gemini(monkeypatch)

    _mock_client_returning(monkeypatch, side_effect=TimeoutError("timed out"))
    with pytest.raises(extractor.ExtractionError, match="timed out"):
        extractor.extract_invoice_data(b"%PDF-1.4", "application/pdf")

    _mock_client_returning(monkeypatch, side_effect=ConnectionError("offline"))
    with pytest.raises(extractor.ExtractionError, match="network"):
        extractor.extract_invoice_data(b"%PDF-1.4", "application/pdf")


def test_error_message_never_exposes_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    secret_key = "SUPER_SECRET_FAKE_KEY_999"
    _patch_configured_gemini(monkeypatch, api_key=secret_key)
    api_err = genai_errors.APIError(
        401,
        {"error": {"message": f"Invalid key {secret_key}"}},
    )
    _mock_client_returning(monkeypatch, side_effect=api_err)

    with pytest.raises(extractor.ExtractionError) as exc_info:
        extractor.extract_invoice_data(b"%PDF-1.4", "application/pdf")

    assert secret_key not in str(exc_info.value)


def test_build_client_disables_sdk_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    mock_client_cls = MagicMock()
    monkeypatch.setattr(extractor.genai, "Client", mock_client_cls)

    extractor._build_client("test-placeholder-key-not-real")

    mock_client_cls.assert_called_once()
    kwargs = mock_client_cls.call_args.kwargs
    assert kwargs["api_key"] == "test-placeholder-key-not-real"
    http_opts = kwargs["http_options"]
    assert http_opts.timeout == extractor.REQUEST_TIMEOUT_MS
    assert http_opts.retry_options is not None
    assert http_opts.retry_options.attempts == 1
