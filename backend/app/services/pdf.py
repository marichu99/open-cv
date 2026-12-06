"""PDF -> image conversion for the upload pipeline.

Agents (and bulk-ingest jobs pulling scanned forms straight from the IEBC
portal) sometimes have a Form 34A as a PDF rather than a phone photo.
Rendering the first page to an image here lets it enter the exact same
storage/extraction path as a photo upload — nothing downstream needs to
know the submission originated as a PDF.

The page is rendered straight to MAX_STORED_DIMENSION on its long edge and
saved as JPEG. A fixed 150 DPI used to turn large scanned pages into
~3500x4900 PNGs of ~4 MB: about 2 s to render, then stored, re-downloaded
and shrunk again before Claude (which reads at most 1568 px) ever saw it.
2000 px still leaves the stored copy comfortably legible for reviewers.
"""

import io

import fitz  # PyMuPDF
from PIL import Image
from werkzeug.datastructures import FileStorage

#: Longest edge of the stored image, shared with the browser-side photo
#: shrink (frontend/src/lib/image.ts). Deliberately above Claude's 1568 px
#: input cap so the stored copy stays sharper than what the model reads.
MAX_STORED_DIMENSION = 2000
#: Never render a small page above this, so it isn't upscaled into a blur.
MAX_PDF_DPI = 200
JPEG_QUALITY = 85


def is_pdf(file_storage: FileStorage) -> bool:
    filename = (file_storage.filename or "").lower()
    if filename.endswith(".pdf"):
        return True
    return (file_storage.mimetype or "").lower() == "application/pdf"


def pdf_first_page_to_image(file_storage: FileStorage) -> FileStorage:
    """Renders the first page of a PDF upload to a JPEG, returned as a
    FileStorage so it can be handed to LocalStorage.save() / the extraction
    service exactly like a photo upload. Multi-page PDFs only use page 1 —
    Form 34A is a single results page per polling station."""
    file_storage.stream.seek(0)
    pdf_bytes = file_storage.read()

    try:
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    except Exception as exc:
        raise ValueError(f"Could not read PDF: {exc}") from exc

    try:
        if doc.page_count == 0:
            raise ValueError("PDF has no pages")
        page = doc[0]
        longest_pt = max(page.rect.width, page.rect.height) or 1  # PDF points, 72 per inch
        zoom = min(MAX_STORED_DIMENSION / longest_pt, MAX_PDF_DPI / 72)
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False, colorspace=fitz.csRGB)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    finally:
        doc.close()

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=JPEG_QUALITY, optimize=True)
    buf.seek(0)
    base_name = (file_storage.filename or "form").rsplit(".", 1)[0]
    return FileStorage(stream=buf, filename=f"{base_name}.jpg", content_type="image/jpeg")
