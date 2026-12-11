from pathlib import Path

import reportlab
from PIL import Image
from pypdf import PdfReader, PdfWriter
from reportlab.pdfgen import canvas

from server.searchable_pdf import write_searchable_pdf

FONT = Path(reportlab.__file__).parent / "fonts" / "Vera.ttf"


def test_scan_keeps_page_order_and_rotation_after_text_overlay(tmp_path):
    scan = tmp_path / "page.pdf"
    source = tmp_path / "original.pdf"
    result = tmp_path / "export.pdf"
    Image.new("RGB", (320, 240), "white").save(scan, "PDF")
    page = PdfReader(scan).pages[0]
    writer = PdfWriter()
    writer.add_page(page)
    writer.add_page(page).rotate(90)
    with source.open("wb") as stream:
        writer.write(stream)

    bounds = [(10, 10), (120, 10), (120, 27), (10, 27)]
    observed = [((320, 240), [("First source page", bounds)]), ((240, 320), [("Second source page", bounds)])]
    assert write_searchable_pdf(source, result, observed, FONT)
    opened = PdfReader(result)
    assert [page.extract_text().strip() for page in opened.pages] == ["First source page", "Second source page"]
    assert [(page.mediabox.width, page.mediabox.height) for page in opened.pages] == [(320, 240), (240, 320)]


def test_existing_pdf_text_is_not_duplicated(tmp_path):
    source = tmp_path / "text.pdf"
    result = tmp_path / "not-created.pdf"
    pdf = canvas.Canvas(str(source))
    pdf.drawString(50, 150, "Original text")
    pdf.save()
    bounds = [(10, 10), (120, 10), (120, 27), (10, 27)]
    assert not write_searchable_pdf(source, result, [((320, 240), [("Original text", bounds)])], FONT)
    assert not result.exists()
