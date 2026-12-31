"""Offline unit tests for document validation and preview rendering (`preview.py`)."""

from __future__ import annotations

import hashlib
import io

import pymupdf
import pytest
from PIL import Image

import config
from preview import (
    InvoiceFileError,
    PreparedInvoice,
    compute_sha256,
    prepare_invoice,
)


def _make_pdf_bytes(page_count: int = 1, password: str | None = None) -> bytes:
    """Create a synthetic PDF in memory using PyMuPDF."""
    doc = pymupdf.open()
    for i in range(page_count):
        page = doc.new_page(width=400, height=300)
        page.insert_text((40, 60), f"Synthetic Invoice Page {i + 1}")
    if password:
        data = doc.tobytes(
            encryption=pymupdf.PDF_ENCRYPT_AES_256,
            owner_pw=password,
            user_pw=password,
        )
    else:
        data = doc.tobytes()
    doc.close()
    return data


def _make_image_bytes(fmt: str = "PNG", size: tuple[int, int] = (200, 120)) -> bytes:
    """Create a synthetic PNG or JPEG image in memory using Pillow."""
    img = Image.new("RGB", size, color=(240, 245, 250))
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


def test_valid_pdf_creates_prepared_invoice_and_png_preview() -> None:
    pdf_bytes = _make_pdf_bytes(page_count=1)
    prepared = prepare_invoice("synthetic_invoice.pdf", pdf_bytes)

    assert isinstance(prepared, PreparedInvoice)
    assert prepared.file_name == "synthetic_invoice.pdf"
    assert prepared.mime_type == "application/pdf"
    assert prepared.file_bytes == pdf_bytes
    assert prepared.file_hash == hashlib.sha256(pdf_bytes).hexdigest()
    assert prepared.page_count == 1
    assert len(prepared.preview_images) == 1
    assert prepared.warnings == []

    # Verify preview is a valid PNG rendered at roughly 150 DPI (400pt * 150/72 ≈ 833px).
    assert prepared.preview_images[0].startswith(b"\x89PNG\r\n\x1a\n")
    with Image.open(io.BytesIO(prepared.preview_images[0])) as preview_img:
        assert preview_img.format == "PNG"
        assert 800 <= preview_img.width <= 860


def test_valid_png_creates_preview_and_preserves_bytes() -> None:
    png_bytes = _make_image_bytes(fmt="PNG")
    prepared = prepare_invoice("scan.png", png_bytes)

    assert prepared.mime_type == "image/png"
    assert prepared.page_count == 1
    assert prepared.file_bytes == png_bytes
    assert len(prepared.preview_images) == 1
    assert prepared.preview_images[0].startswith(b"\x89PNG\r\n\x1a\n")


def test_valid_jpg_creates_png_preview_and_preserves_jpg_bytes() -> None:
    jpg_bytes = _make_image_bytes(fmt="JPEG")
    prepared = prepare_invoice("photo.jpg", jpg_bytes)

    assert prepared.mime_type == "image/jpeg"
    assert prepared.page_count == 1
    assert prepared.file_bytes == jpg_bytes
    assert len(prepared.preview_images) == 1
    assert prepared.preview_images[0].startswith(b"\x89PNG\r\n\x1a\n")


def test_exif_orientation_transposed_in_preview() -> None:
    # Create a wide 200x100 JPEG with EXIF Orientation=6 (rotate 90° CW -> 100x200).
    img = Image.new("RGB", (200, 100), color=(255, 255, 255))
    exif = Image.Exif()
    exif[274] = 6  # Orientation tag
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif.tobytes())
    jpg_bytes = buf.getvalue()

    prepared = prepare_invoice("rotated.jpeg", jpg_bytes)
    with Image.open(io.BytesIO(prepared.preview_images[0])) as preview_img:
        assert preview_img.size == (100, 200)


def test_compute_sha256_returns_lowercase_digest() -> None:
    sample = b"smartdocs-synthetic-invoice"
    digest = compute_sha256(sample)
    assert digest == hashlib.sha256(sample).hexdigest().lower()
    assert len(digest) == 64


def test_fake_txt_containing_pdf_bytes_rejected() -> None:
    pdf_bytes = _make_pdf_bytes(page_count=1)
    with pytest.raises(InvoiceFileError, match="Unsupported file type"):
        prepare_invoice("disguised.txt", pdf_bytes)


def test_fake_pdf_containing_text_bytes_rejected() -> None:
    with pytest.raises(InvoiceFileError, match="valid PDF"):
        prepare_invoice("not_really.pdf", b"Hello, this is plain text.")


def test_extension_image_signature_mismatch_rejected() -> None:
    png_bytes = _make_image_bytes(fmt="PNG")
    with pytest.raises(InvoiceFileError, match="does not match"):
        prepare_invoice("actually_png.jpg", png_bytes)


def test_corrupt_pdf_rejected() -> None:
    with pytest.raises(InvoiceFileError, match="corrupted|invalid"):
        prepare_invoice("corrupt.pdf", b"%PDF-1.7\nthis is corrupted garbage bytes")


def test_corrupt_image_rejected() -> None:
    with pytest.raises(InvoiceFileError, match="corrupted|not a valid image"):
        prepare_invoice("corrupt.png", b"\x89PNG\r\n\x1a\nnot_a_real_png")


def test_oversized_file_rejected() -> None:
    oversized = b"%PDF-" + (b"0" * (config.MAX_FILE_SIZE_BYTES + 1))
    with pytest.raises(InvoiceFileError, match="exceeds the maximum allowed limit"):
        prepare_invoice("huge.pdf", oversized)


def test_empty_file_rejected() -> None:
    with pytest.raises(InvoiceFileError, match="empty"):
        prepare_invoice("empty.pdf", b"")


def test_pdf_more_than_five_pages_rejected() -> None:
    pdf_bytes = _make_pdf_bytes(page_count=6)
    with pytest.raises(InvoiceFileError, match="maximum allowed limit of 5 pages"):
        prepare_invoice("six_pages.pdf", pdf_bytes)


def test_pdf_more_than_three_pages_returns_warning_and_previews() -> None:
    pdf_bytes = _make_pdf_bytes(page_count=4)
    prepared = prepare_invoice("four_pages.pdf", pdf_bytes)

    assert prepared.page_count == 4
    assert len(prepared.preview_images) == 4
    assert len(prepared.warnings) == 1
    assert "4 pages" in prepared.warnings[0]


def test_encrypted_pdf_rejected() -> None:
    encrypted_bytes = _make_pdf_bytes(page_count=1, password="secret")
    with pytest.raises(InvoiceFileError, match="password-protected|encrypted"):
        prepare_invoice("locked.pdf", encrypted_bytes)
