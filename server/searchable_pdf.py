"""Add an invisible OCR layer without re-rendering the original PDF artwork."""

from io import BytesIO
from math import isfinite
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from pypdf.generic import ContentStream, NameObject
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

FONT_PATH = Path("/opt/ocrhub-fonts/NotoSansCJKsc-VF.ttf")
FONT_NAME = "OCRHubSearchLayer"
MAX_PDF_BYTES = 20 * 1024 * 1024


def layer_for_page(width, height, raster_size, lines):
    pdf = BytesIO()
    layer = canvas.Canvas(pdf, pagesize=(width, height), pageCompression=1)
    scale_x, scale_y = width / raster_size[0], height / raster_size[1]
    for text, quad in lines:
        if not text.strip():
            continue
        if not all(isfinite(value) for point in quad for value in point):
            raise ValueError("Non-finite OCR coordinates")
        left, right = min(point[0] for point in quad), max(point[0] for point in quad)
        top, bottom = min(point[1] for point in quad), max(point[1] for point in quad)
        if right <= left or bottom <= top:
            continue
        size = max(1.0, (bottom - top) * scale_y * 0.85)
        text_width = pdfmetrics.stringWidth(text, FONT_NAME, size)
        if text_width <= 0:
            continue
        cursor = layer.beginText(left * scale_x, height - bottom * scale_y + size * 0.15)
        cursor.setFont(FONT_NAME, size)
        cursor.setTextRenderMode(3)
        cursor.setHorizScale((right - left) * scale_x / text_width * 100)
        cursor.textOut(text)
        layer.drawText(cursor)
    layer.showPage()
    layer.save()
    return PdfReader(pdf).pages[0]


class BoundedPdf(BytesIO):
    def write(self, data):
        if self.tell() + len(data) > MAX_PDF_BYTES:
            raise ValueError("Searchable PDF exceeds export limit")
        return super().write(data)


def write_searchable_pdf(source, destination, observations, font=FONT_PATH):
    reader = PdfReader(source)
    if reader.is_encrypted or reader.root_object.get("/AcroForm") or len(reader.pages) != len(observations):
        return False
    # Keep files with interactive or visible annotations in their original form.
    if any(page.get("/Annots") or page.get("/AA") for page in reader.pages):
        return False

    pdfmetrics.registerFont(TTFont(FONT_NAME, str(font)))
    writer = PdfWriter()
    added_text = False
    for source_page, (raster_size, lines) in zip(reader.pages, observations, strict=True):
        exclude = ("/B", "/Metadata", "/PieceInfo", "/Thumb")
        if source_page.extract_text().strip() or not lines:
            writer.add_page(source_page, excluded_keys=exclude)
            continue
        page = writer.add_page(source_page, excluded_keys=(*exclude, "/Contents"))
        if (contents := source_page.get_contents()) is not None:
            # Merging rewrites the content stream. Do not mutate one shared by two source pages.
            page[NameObject("/Contents")] = ContentStream(contents, reader)
        if page.rotation:
            page.transfer_rotation_to_content()
        box = page.mediabox
        layer = layer_for_page(float(box.width), float(box.height), raster_size, lines)
        page.merge_translated_page(layer, float(box.left), float(box.bottom))
        added_text = True

    if not added_text:
        return False
    buffer = BoundedPdf()
    writer.write(buffer)
    destination.write_bytes(buffer.getbuffer())
    return True
