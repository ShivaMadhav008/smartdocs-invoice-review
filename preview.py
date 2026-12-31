"""Document validation, SHA-256 hashing, and preview rendering.

Design highlights:
- Validates BOTH the file extension AND the real file contents (magic bytes
  and parser verification) to catch renamed or corrupt uploads.
- Rejects empty files, oversized files (> `config.MAX_FILE_SIZE_MB`),
  encrypted/password-protected PDFs, and PDFs over `config.MAX_PDF_PAGES`.
- Adds a non-blocking warning when a PDF exceeds
  `config.PDF_PAGE_WARNING_THRESHOLD` pages.
- Renders PDF pages at ~150 DPI with PyMuPDF and normalizes image orientation
  with Pillow (`ImageOps.exif_transpose`).
- Always preserves the original `file_bytes` untouched for Gemini extraction.
"""

from __future__ import annotations

import hashlib
import io
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf
from PIL import Image, ImageOps, UnidentifiedImageError

import config

PREVIEW_DPI = 150
_PDF_MAGIC_HEADER = b"%PDF-"
_PDF_HEADER_SCAN_BYTES = 1024
_EXTENSION_TO_PIL_FORMAT: dict[str, str] = {
    ".png": "PNG",
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
}


class InvoiceFileError(Exception):
    """Raised when an uploaded invoice fails file validation or previewing."""


@dataclass
class PreparedInvoice:
    """Validated upload ready for duplicate hashing, preview UI, and extraction."""

    file_name: str
    mime_type: str
    file_bytes: bytes
    file_hash: str
    page_count: int
    preview_images: list[bytes]
    warnings: list[str] = field(default_factory=list)


def compute_sha256(file_bytes: bytes) -> str:
    """Return the lowercase SHA-256 hexadecimal digest of `file_bytes`."""
    return hashlib.sha256(file_bytes).hexdigest().lower()


def _validate_basic_file(file_name: str, file_bytes: bytes) -> tuple[str, str]:
    """Validate filename extension, non-empty content, and max file size.

    Returns `(extension, mime_type)`.
    """
    if not file_bytes:
        raise InvoiceFileError("The uploaded file is empty. Please upload a valid invoice.")

    if len(file_bytes) > config.MAX_FILE_SIZE_BYTES:
        size_mb = len(file_bytes) / (1024 * 1024)
        raise InvoiceFileError(
            f"File size ({size_mb:.1f} MB) exceeds the maximum allowed limit "
            f"of {config.MAX_FILE_SIZE_MB} MB."
        )

    ext = Path(file_name).suffix.lower()
    if ext not in config.ALLOWED_EXTENSIONS:
        allowed = ", ".join(e.lstrip(".").upper() for e in config.ALLOWED_EXTENSIONS)
        raise InvoiceFileError(
            f"Unsupported file type '{ext or 'unknown'}'. Please upload one of: {allowed}."
        )

    return ext, config.ALLOWED_MIME_TYPES[ext]


def _process_pdf(file_bytes: bytes) -> tuple[int, list[bytes], list[str]]:
    """Validate a PDF document and render each page to PNG preview bytes (~150 DPI)."""
    if _PDF_MAGIC_HEADER not in file_bytes[:_PDF_HEADER_SCAN_BYTES]:
        raise InvoiceFileError(
            "This file does not appear to be a valid PDF (missing PDF header). "
            "It may be renamed or corrupted."
        )

    warnings: list[str] = []
    preview_images: list[bytes] = []
    doc: pymupdf.Document | None = None

    try:
        doc = pymupdf.open(stream=file_bytes, filetype="pdf")
    except Exception as exc:
        raise InvoiceFileError(
            "Could not open the uploaded PDF. The file may be corrupted or invalid."
        ) from exc

    try:
        if doc.is_encrypted or doc.needs_pass:
            raise InvoiceFileError(
                "This PDF is password-protected or encrypted. "
                "Please upload an unlocked copy."
            )

        page_count = doc.page_count
        if page_count <= 0:
            raise InvoiceFileError("The uploaded PDF contains no pages.")

        if page_count > config.MAX_PDF_PAGES:
            raise InvoiceFileError(
                f"PDF has {page_count} pages, which exceeds the maximum allowed "
                f"limit of {config.MAX_PDF_PAGES} pages."
            )

        if page_count > config.PDF_PAGE_WARNING_THRESHOLD:
            warnings.append(
                f"PDF has {page_count} pages (exceeds the "
                f"{config.PDF_PAGE_WARNING_THRESHOLD}-page review guideline) — "
                "please verify all pages carefully."
            )

        # PyMuPDF defaults to 72 DPI, so scale by 150/72 for ~150 DPI previews.
        zoom = PREVIEW_DPI / 72.0
        matrix = pymupdf.Matrix(zoom, zoom)

        for page_index in range(page_count):
            page = doc.load_page(page_index)
            pixmap = page.get_pixmap(matrix=matrix, alpha=False)
            preview_images.append(pixmap.tobytes("png"))

        return page_count, preview_images, warnings
    except InvoiceFileError:
        raise
    except Exception as exc:
        raise InvoiceFileError(
            "Failed to render PDF preview images. The file may be damaged."
        ) from exc
    finally:
        if doc is not None:
            doc.close()


def _process_image(file_bytes: bytes, ext: str) -> tuple[int, list[bytes], list[str]]:
    """Verify an uploaded image's real format and render an EXIF-normalized PNG preview."""
    expected_format = _EXTENSION_TO_PIL_FORMAT[ext]

    # Step 1: Verify real image header & integrity with `verify()`.
    try:
        with Image.open(io.BytesIO(file_bytes)) as img:
            actual_format = (img.format or "").upper()
            if actual_format != expected_format:
                raise InvoiceFileError(
                    f"File extension '{ext}' does not match the actual image content "
                    f"({actual_format or 'unknown format'})."
                )
            img.verify()
    except InvoiceFileError:
        raise
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError) as exc:
        raise InvoiceFileError(
            "Could not read the uploaded image. The file may be corrupted or not a valid image."
        ) from exc

    # Step 2: Reopen after verify() (Pillow closes/invalidates the verified handle),
    # apply EXIF orientation correction, and export a clean PNG preview.
    try:
        with Image.open(io.BytesIO(file_bytes)) as img:
            normalized = ImageOps.exif_transpose(img)
            if normalized.mode not in ("RGB", "RGBA"):
                normalized = normalized.convert("RGB")
            output = io.BytesIO()
            normalized.save(output, format="PNG")
            preview_bytes = output.getvalue()
    except Exception as exc:
        raise InvoiceFileError(
            "Failed to generate a preview for the uploaded image. The file may be damaged."
        ) from exc

    return 1, [preview_bytes], []


def prepare_invoice(file_name: str, file_bytes: bytes) -> PreparedInvoice:
    """Validate an uploaded invoice, hash it, and build PNG preview images.

    Preserves the original `file_bytes` untouched so downstream Gemini extraction
    receives the exact uploaded document.
    """
    ext, mime_type = _validate_basic_file(file_name, file_bytes)
    file_hash = compute_sha256(file_bytes)

    if ext == ".pdf":
        page_count, preview_images, warnings = _process_pdf(file_bytes)
    else:
        page_count, preview_images, warnings = _process_image(file_bytes, ext)

    return PreparedInvoice(
        file_name=file_name,
        mime_type=mime_type,
        file_bytes=file_bytes,
        file_hash=file_hash,
        page_count=page_count,
        preview_images=preview_images,
        warnings=warnings,
    )
