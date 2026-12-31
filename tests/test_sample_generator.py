"""Offline tests for the synthetic invoice generator (`scripts/generate_sample_invoices.py`)."""

from __future__ import annotations

import hashlib
import importlib.util
from pathlib import Path

import pytest

import preview

SCRIPT_PATH = (
    Path(__file__).resolve().parent.parent
    / "scripts"
    / "generate_sample_invoices.py"
)


def _load_generator_module():
    spec = importlib.util.spec_from_file_location("generate_sample_invoices", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    import sys

    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_generator_creates_seven_valid_and_reproducible_files(tmp_path: Path) -> None:
    gen = _load_generator_module()
    dir_a = tmp_path / "run_a"
    dir_b = tmp_path / "run_b"

    summary_a = gen.generate_all(output_dir=dir_a)
    summary_b = gen.generate_all(output_dir=dir_b)

    assert len(summary_a) == 7
    assert len(summary_b) == 7

    hashes_a = {row["filename"]: row["sha256"] for row in summary_a}
    hashes_b = {row["filename"]: row["sha256"] for row in summary_b}

    # Reproducibility: running twice produces identical bytes/hashes.
    assert hashes_a == hashes_b

    # Distinctness: T01, T02b, and T06 must have different SHA-256 hashes.
    assert hashes_a["T01_greenfield_clean.pdf"] != hashes_a["T02b_greenfield_variant_duplicate.pdf"]
    assert hashes_a["T01_greenfield_clean.pdf"] != hashes_a["T06_greenfield_near_duplicate.pdf"]

    # Validate the 6 real PDF/PNG files through preview.py (zero API calls).
    for name in (
        "T01_greenfield_clean.pdf",
        "T02b_greenfield_variant_duplicate.pdf",
        "T03_riverbend_math_error.pdf",
        "T04_northside_missing_info.pdf",
        "T05_messy_scanned_invoice.png",
        "T06_greenfield_near_duplicate.pdf",
    ):
        file_path = dir_a / name
        raw_bytes = file_path.read_bytes()
        assert len(raw_bytes) > 0
        prepared = preview.prepare_invoice(name, raw_bytes)
        assert prepared.page_count == 1
        assert len(prepared.preview_images) == 1
        assert prepared.file_hash == hashlib.sha256(raw_bytes).hexdigest().lower()

    # T07 must be plain text disguised as .pdf and rejected by preview.py.
    t07_bytes = (dir_a / "T07_fake_renamed_invoice.pdf").read_bytes()
    assert not t07_bytes.startswith(b"%PDF-")
    with pytest.raises(preview.InvoiceFileError, match="valid PDF"):
        preview.prepare_invoice("T07_fake_renamed_invoice.pdf", t07_bytes)
