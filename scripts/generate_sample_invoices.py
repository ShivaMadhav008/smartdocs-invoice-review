"""Generate 7 reproducible, 100% synthetic test invoices for SmartDocs Phase 5.

Uses ONLY already-installed PyMuPDF (`pymupdf`) and Pillow (`PIL`).
No real supplier, customer, personal, or banking data is used.

Usage:
    python scripts/generate_sample_invoices.py
"""

from __future__ import annotations

import hashlib
import io
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import pymupdf
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "sample_invoices"

PAGE_WIDTH = 595
PAGE_HEIGHT = 842

# Clean muted colors (RGB 0..1 for PyMuPDF)
COLOR_NAVY = (0.12, 0.22, 0.36)
COLOR_TEXT = (0.13, 0.13, 0.13)
COLOR_MUTED = (0.42, 0.45, 0.49)
COLOR_SYNTH_BG = (0.99, 0.94, 0.94)
COLOR_SYNTH_TEXT = (0.65, 0.15, 0.15)
COLOR_TABLE_HEADER = (0.92, 0.94, 0.97)
COLOR_BORDER = (0.78, 0.81, 0.85)


@dataclass(frozen=True)
class InvoiceLine:
    description: str
    qty: str
    unit_price: str
    line_total: str


@dataclass(frozen=True)
class SyntheticInvoiceSpec:
    filename: str
    vendor_name: str
    vendor_address: str
    invoice_number: Optional[str]
    invoice_date: str
    due_date: Optional[str]
    currency: str
    line_items: tuple[InvoiceLine, ...]
    subtotal: Optional[str]
    tax_label: Optional[str]
    tax_amount: Optional[str]
    grand_total: str
    subtitle: str = "TAX INVOICE"
    footer_note: str = (
        "SYNTHETIC TEST DOCUMENT — Generated for SmartDocs hiring assignment only."
    )
    header_offset_y: float = 0.0
    show_missing_placeholders: bool = False


def _render_invoice_pdf_bytes(spec: SyntheticInvoiceSpec) -> bytes:
    """Render a clean, crisp, synthetic invoice PDF in memory using PyMuPDF."""
    doc = pymupdf.open()
    page = doc.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)

    # Top watermark banner marking the file clearly as synthetic
    banner_rect = pymupdf.Rect(36, 20, PAGE_WIDTH - 36, 44)
    page.draw_rect(banner_rect, color=COLOR_SYNTH_TEXT, fill=COLOR_SYNTH_BG, width=0.6)
    page.insert_text(
        (54, 36),
        "SYNTHETIC TEST INVOICE  -  NOT A REAL SUPPLIER OR PAYMENT DOCUMENT",
        fontsize=9.5,
        fontname="helv",
        color=COLOR_SYNTH_TEXT,
    )

    y = 78 + spec.header_offset_y

    # Vendor heading
    page.insert_text(
        (40, y),
        spec.vendor_name,
        fontsize=18,
        fontname="hebo",
        color=COLOR_NAVY,
    )
    page.insert_text(
        (40, y + 18),
        spec.vendor_address,
        fontsize=9.5,
        fontname="helv",
        color=COLOR_MUTED,
    )

    # Document title on top right
    page.insert_text(
        (420, y),
        spec.subtitle,
        fontsize=14,
        fontname="hebo",
        color=COLOR_NAVY,
    )

    # Divider line
    y += 42
    page.draw_line((40, y), (PAGE_WIDTH - 40, y), color=COLOR_BORDER, width=1.0)
    y += 26

    # Bill-to block (left) and Invoice metadata (right)
    page.insert_text((40, y), "BILL TO:", fontsize=9, fontname="hebo", color=COLOR_MUTED)
    page.insert_text(
        (40, y + 16),
        "City Council Accounts Payable (Fictional)",
        fontsize=10.5,
        fontname="hebo",
        color=COLOR_TEXT,
    )
    page.insert_text(
        (40, y + 32),
        "100 Civic Plaza, Example Town (Synthetic)",
        fontsize=9.5,
        fontname="helv",
        color=COLOR_MUTED,
    )

    meta_rows: list[tuple[str, str]] = []
    if spec.invoice_number is not None:
        meta_rows.append(("Invoice Number:", spec.invoice_number))
    elif spec.show_missing_placeholders:
        meta_rows.append(("Invoice Number:", ""))

    meta_rows.append(("Invoice Date:", spec.invoice_date))

    if spec.due_date is not None:
        meta_rows.append(("Due Date:", spec.due_date))

    meta_rows.append(("Currency:", spec.currency))

    meta_y = y
    for label, value in meta_rows:
        page.insert_text(
            (350, meta_y),
            label,
            fontsize=10,
            fontname="hebo",
            color=COLOR_MUTED,
        )
        if value:
            page.insert_text(
                (445, meta_y),
                value,
                fontsize=10,
                fontname="helv",
                color=COLOR_TEXT,
            )
        meta_y += 18

    y = max(y + 62, meta_y + 20)

    # Line items table header
    col_x_desc = 46
    col_x_qty = 355
    col_x_price = 420
    col_x_total = 495

    header_rect = pymupdf.Rect(40, y, PAGE_WIDTH - 40, y + 26)
    page.draw_rect(header_rect, color=COLOR_BORDER, fill=COLOR_TABLE_HEADER, width=0.6)
    page.insert_text((col_x_desc, y + 17), "Description", fontsize=10, fontname="hebo", color=COLOR_NAVY)
    page.insert_text((col_x_qty, y + 17), "Qty", fontsize=10, fontname="hebo", color=COLOR_NAVY)
    page.insert_text((col_x_price, y + 17), "Unit Price", fontsize=10, fontname="hebo", color=COLOR_NAVY)
    page.insert_text((col_x_total, y + 17), "Line Total", fontsize=10, fontname="hebo", color=COLOR_NAVY)
    y += 26

    # Line item rows
    row_height = 28
    for item in spec.line_items:
        row_rect = pymupdf.Rect(40, y, PAGE_WIDTH - 40, y + row_height)
        page.draw_rect(row_rect, color=COLOR_BORDER, width=0.4)
        page.insert_text((col_x_desc, y + 18), item.description, fontsize=10, fontname="helv", color=COLOR_TEXT)
        page.insert_text((col_x_qty, y + 18), item.qty, fontsize=10, fontname="helv", color=COLOR_TEXT)
        page.insert_text((col_x_price, y + 18), item.unit_price, fontsize=10, fontname="helv", color=COLOR_TEXT)
        page.insert_text((col_x_total, y + 18), item.line_total, fontsize=10, fontname="helv", color=COLOR_TEXT)
        y += row_height

    y += 26

    # Totals summary block (right side)
    if spec.subtotal is not None:
        page.insert_text((360, y), "Subtotal:", fontsize=10.5, fontname="helv", color=COLOR_MUTED)
        page.insert_text((495, y), spec.subtotal, fontsize=10.5, fontname="helv", color=COLOR_TEXT)
        y += 20

    if spec.tax_label is not None and spec.tax_amount is not None:
        page.insert_text((360, y), spec.tax_label, fontsize=10.5, fontname="helv", color=COLOR_MUTED)
        page.insert_text((495, y), spec.tax_amount, fontsize=10.5, fontname="helv", color=COLOR_TEXT)
        y += 20

    y += 4
    total_rect = pymupdf.Rect(350, y - 4, PAGE_WIDTH - 40, y + 26)
    page.draw_rect(total_rect, color=COLOR_NAVY, fill=COLOR_TABLE_HEADER, width=1.0)
    page.insert_text((360, y + 15), "Grand Total:", fontsize=12, fontname="hebo", color=COLOR_NAVY)
    page.insert_text(
        (485, y + 15),
        f"{spec.currency} {spec.grand_total}",
        fontsize=11.5,
        fontname="hebo",
        color=COLOR_NAVY,
    )

    # Fictional payment note (no real bank numbers)
    page.insert_text(
        (40, PAGE_HEIGHT - 86),
        "Payment Reference: SYNTHETIC-DEMO-ONLY (no real bank account details included).",
        fontsize=9,
        fontname="helv",
        color=COLOR_MUTED,
    )

    # Footer
    page.draw_line((40, PAGE_HEIGHT - 56), (PAGE_WIDTH - 40, PAGE_HEIGHT - 56), color=COLOR_BORDER, width=0.6)
    page.insert_text(
        (40, PAGE_HEIGHT - 40),
        spec.footer_note,
        fontsize=8.5,
        fontname="helv",
        color=COLOR_MUTED,
    )

    # Fixed metadata & `no_new_id=True` help keep generated PDFs reproducible.
    doc.set_metadata(
        {
            "title": spec.filename,
            "author": "SmartDocs Synthetic Generator",
            "subject": "Synthetic Test Invoice",
            "creator": "generate_sample_invoices.py",
            "producer": "PyMuPDF",
            "creationDate": "D:20261231000000Z",
            "modDate": "D:20261231000000Z",
        }
    )
    pdf_bytes = doc.tobytes(no_new_id=True)
    doc.close()
    return pdf_bytes


def _make_messy_scan_png(pdf_bytes: bytes) -> bytes:
    """Convert a crisp PDF page into a realistic, readable scanned PNG via Pillow."""
    doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    page = doc.load_page(0)
    zoom = 180 / 72.0
    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    clean_png = pixmap.tobytes("png")
    doc.close()

    rng = random.Random(42)
    base = Image.open(io.BytesIO(clean_png)).convert("RGB")
    w, h = base.size

    # 1. Subtle uneven lighting/shadow overlay (darker toward bottom-right corner)
    shade_small = Image.new("RGB", (8, 8))
    shade_pixels = []
    for gy in range(8):
        for gx in range(8):
            # Range roughly 222..255 for gentle natural shadow
            factor = 1.0 - (0.06 * (gx / 7.0) + 0.08 * (gy / 7.0))
            tint = rng.randint(-3, 3)
            r = max(205, min(255, int(252 * factor) + tint))
            g = max(202, min(255, int(248 * factor) + tint))
            b = max(195, min(255, int(240 * factor) + tint))
            shade_pixels.append((r, g, b))
    shade_small.putdata(shade_pixels)
    lighting = shade_small.resize((w, h), resample=Image.Resampling.BILINEAR)

    # Multiply base image by uneven warm paper lighting
    from PIL import ImageChops

    paper = ImageChops.multiply(base, lighting)

    # 2. Subtle paper speck noise (fast sparse flecks + light dust)
    draw = ImageDraw.Draw(paper)
    for _ in range(900):
        px = rng.randint(0, w - 1)
        py = rng.randint(0, h - 1)
        tone = rng.randint(145, 210)
        radius = rng.choice((0, 0, 1))
        if radius == 0:
            draw.point((px, py), fill=(tone, tone - 2, tone - 5))
        else:
            draw.ellipse((px, py, px + 1, py + 1), fill=(tone, tone - 2, tone - 5))

    # 3. Slight Gaussian blur to mimic an older scanner / phone camera
    blurred = paper.filter(ImageFilter.GaussianBlur(radius=0.8))

    # 4. Gentle contrast drop
    softened = ImageEnhance.Contrast(blurred).enhance(0.92)

    # 5. Rotate ~4 degrees counter-clockwise onto a scanner-bed gray background
    rotated = softened.rotate(
        4.0,
        resample=Image.Resampling.BICUBIC,
        expand=True,
        fillcolor=(218, 218, 214),
    )

    out = io.BytesIO()
    rotated.save(out, format="PNG")
    return out.getvalue()


def _build_specs() -> list[SyntheticInvoiceSpec]:
    """Return the specifications for T01, T02b, T03, T04, T05, and T06."""
    greenfield_items = (
        InvoiceLine("Recycled A4 Copy Paper (Case)", "5", "40.00", "200.00"),
        InvoiceLine("Laser Printer Toner Cartridge", "1", "150.00", "150.00"),
        InvoiceLine("Ballpoint Pens & Folders Pack", "10", "10.00", "100.00"),
    )

    return [
        SyntheticInvoiceSpec(
            filename="T01_greenfield_clean.pdf",
            vendor_name="Greenfield Office Supplies Ltd",
            vendor_address="24 Market Lane, Fictional District (Synthetic Supplier)",
            invoice_number="GF-2026-101",
            invoice_date="2026-12-01",
            due_date="2026-12-31",
            currency="USD",
            line_items=greenfield_items,
            subtotal="450.00",
            tax_label="Tax (10%):",
            tax_amount="45.00",
            grand_total="495.00",
            subtitle="TAX INVOICE",
            footer_note="SYNTHETIC TEST T01 (Clean Baseline) — Not a real supplier invoice.",
        ),
        SyntheticInvoiceSpec(
            filename="T02b_greenfield_variant_duplicate.pdf",
            vendor_name="Greenfield Office Supplies Ltd.",
            vendor_address="24 Market Lane, Fictional District — Duplicate Export Copy",
            invoice_number="gf 2026 101",
            invoice_date="2026-12-01",
            due_date="2026-12-31",
            currency="USD",
            line_items=greenfield_items,
            subtotal="450.00",
            tax_label="Tax (10%):",
            tax_amount="45.00",
            grand_total="495.00",
            subtitle="RE-ISSUED COPY",
            footer_note="SYNTHETIC TEST T02b (Variant Duplicate) — Distinct PDF bytes and SHA-256.",
            header_offset_y=8.0,
        ),
        SyntheticInvoiceSpec(
            filename="T03_riverbend_math_error.pdf",
            vendor_name="Riverbend Print & Copy Ltd",
            vendor_address="88 River Road, Fictional District (Synthetic Supplier)",
            invoice_number="RB-2026-204",
            invoice_date="2026-12-05",
            due_date="2027-01-04",
            currency="USD",
            line_items=(
                InvoiceLine("Council Newsletter Printing", "10", "20.00", "200.00"),
                InvoiceLine("Public Hearing Poster Pack", "5", "30.00", "150.00"),
                InvoiceLine("Binding & Lamination Service", "4", "25.00", "100.00"),
            ),
            subtotal="450.00",
            tax_label="Tax (10%):",
            tax_amount="45.00",
            # Deliberate +30.00 error (true total = 495.00, stated = 525.00)
            grand_total="525.00",
            subtitle="TAX INVOICE",
            footer_note="SYNTHETIC TEST T03 (Deliberate +30.00 Math Error) — Not a real invoice.",
        ),
        SyntheticInvoiceSpec(
            filename="T04_northside_missing_info.pdf",
            vendor_name="Northside Maintenance Services",
            vendor_address="12 North Park Ave, Fictional District (Synthetic Supplier)",
            invoice_number=None,
            invoice_date="2026-12-10",
            due_date=None,
            currency="USD",
            line_items=(
                InvoiceLine("Park Pathway Lighting Repair", "2", "110.00", "220.00"),
                InvoiceLine("Replacement LED Fixtures", "4", "25.00", "100.00"),
            ),
            subtotal="320.00",
            tax_label=None,
            tax_amount=None,
            grand_total="320.00",
            subtitle="INVOICE",
            footer_note="SYNTHETIC TEST T04 (Missing Invoice #, Due Date, and Tax) — Synthetic only.",
        ),
        SyntheticInvoiceSpec(
            filename="T05_messy_scanned_invoice.png",
            vendor_name="Oakridge Facilities Care",
            vendor_address="77 Oakridge Blvd, Fictional District (Synthetic Supplier)",
            invoice_number="OAK-2026-308",
            invoice_date="2026-12-12",
            due_date="2027-01-11",
            currency="USD",
            line_items=(
                InvoiceLine("Community Hall Deep Cleaning", "2", "175.00", "350.00"),
                InvoiceLine("Window & Glass Sanitizing", "5", "30.00", "150.00"),
                InvoiceLine("Eco-Safe Supply Replenishment", "4", "25.00", "100.00"),
            ),
            subtotal="600.00",
            tax_label="Tax (10%):",
            tax_amount="60.00",
            grand_total="660.00",
            subtitle="TAX INVOICE",
            footer_note="SYNTHETIC TEST T05 (Scanned Image Quality Test) — Not a real invoice.",
        ),
        SyntheticInvoiceSpec(
            filename="T06_greenfield_near_duplicate.pdf",
            vendor_name="Greenfield Office Supplies Ltd",
            vendor_address="24 Market Lane, Fictional District (Synthetic Supplier)",
            invoice_number="GF-2026-102",
            invoice_date="2026-12-03",
            due_date="2027-01-02",
            currency="USD",
            line_items=greenfield_items,
            subtotal="450.00",
            tax_label="Tax (10%):",
            tax_amount="45.00",
            grand_total="495.00",
            subtitle="TAX INVOICE",
            footer_note="SYNTHETIC TEST T06 (Near-Duplicate Within 7 Days of T01) — Synthetic only.",
            header_offset_y=4.0,
        ),
    ]


def generate_all(output_dir: Optional[Path] = None) -> list[dict[str, object]]:
    """Generate all 7 synthetic test files into `output_dir` and return metadata."""
    target_dir = Path(output_dir) if output_dir is not None else DEFAULT_OUTPUT_DIR
    target_dir.mkdir(parents=True, exist_ok=True)

    summary: list[dict[str, object]] = []

    for spec in _build_specs():
        pdf_bytes = _render_invoice_pdf_bytes(spec)
        if spec.filename.endswith(".png"):
            file_bytes = _make_messy_scan_png(pdf_bytes)
        else:
            file_bytes = pdf_bytes

        out_path = target_dir / spec.filename
        out_path.write_bytes(file_bytes)
        summary.append(
            {
                "filename": spec.filename,
                "size_bytes": len(file_bytes),
                "sha256": hashlib.sha256(file_bytes).hexdigest().lower(),
            }
        )

    # T07: Fake renamed PDF (plain UTF-8 text given a .pdf extension)
    t07_name = "T07_fake_renamed_invoice.pdf"
    t07_bytes = (
        "SYNTHETIC TEST T07 — FAKE RENAMED FILE\n"
        "This is plain text, NOT a real PDF document.\n"
        "It has a .pdf extension purely to test magic-byte content validation.\n"
        "Expected result: rejected by preview.py with zero Gemini API calls.\n"
    ).encode("utf-8")
    (target_dir / t07_name).write_bytes(t07_bytes)
    summary.append(
        {
            "filename": t07_name,
            "size_bytes": len(t07_bytes),
            "sha256": hashlib.sha256(t07_bytes).hexdigest().lower(),
        }
    )

    return summary


def main() -> None:
    results = generate_all()
    print(f"Generated {len(results)} synthetic test files in {DEFAULT_OUTPUT_DIR}:")
    for row in results:
        print(f"  - {row['filename']} ({row['size_bytes']} bytes, sha256={row['sha256'][:16]}...)")


if __name__ == "__main__":
    main()
