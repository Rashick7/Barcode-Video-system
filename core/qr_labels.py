"""QR label sheet (PDF). Layout copied from the original script: A4, 3 columns x 5 rows,
one QR per record that encodes ONLY the S.No, with the video name and S.No printed below.
Pure Python (qrcode + reportlab) so it also works inside the Android build."""
from __future__ import annotations

import io
import logging
import os
from pathlib import Path
from typing import Callable, Iterable, Optional

from .database import VideoRecord
from .errors import AppError, ValidationError, storage_error_from_oserror

log = logging.getLogger(__name__)

COLUMNS, ROWS = 3, 5
MARGIN = 20
QR_SIZE = 95
NAME_MAX = 38


def make_qr_png(serial: str) -> bytes:
    import qrcode
    qr = qrcode.QRCode(version=None, error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=8, border=3)
    qr.add_data(serial)
    qr.make(fit=True)
    buf = io.BytesIO()
    qr.make_image(fill_color="black", back_color="white").save(buf, format="PNG")
    return buf.getvalue()


def generate_qr_pdf(records: Iterable[VideoRecord], pdf_path,
                    progress: Optional[Callable[[int, int], None]] = None) -> Path:
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.utils import ImageReader
        from reportlab.pdfgen import canvas
    except ImportError as exc:
        raise AppError("QR PDF export needs the 'qrcode' and 'reportlab' packages "
                       "(pip install -r requirements.txt).", detail=repr(exc)) from exc
    records = list(records)
    if not records:
        raise ValidationError("There are no videos yet - add videos first.")
    pdf_path = Path(pdf_path)
    tmp = pdf_path.with_name(pdf_path.name + ".tmp")
    page_w, page_h = A4
    cell_w = (page_w - 2 * MARGIN) / COLUMNS
    cell_h = (page_h - 2 * MARGIN) / ROWS
    per_page = COLUMNS * ROWS
    try:
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        pdf = canvas.Canvas(str(tmp), pagesize=A4)
        for index, rec in enumerate(records):
            pos = index % per_page
            col, row = pos % COLUMNS, pos // COLUMNS
            x = MARGIN + col * cell_w
            y = page_h - MARGIN - (row + 1) * cell_h
            pdf.setStrokeColorRGB(0.75, 0.75, 0.75)
            pdf.rect(x + 4, y + 4, cell_w - 8, cell_h - 8)
            qr_x = x + (cell_w - QR_SIZE) / 2
            qr_y = y + cell_h - QR_SIZE - 25
            pdf.drawImage(ImageReader(io.BytesIO(make_qr_png(rec.serial_number))), qr_x, qr_y,
                          width=QR_SIZE, height=QR_SIZE)
            pdf.setFillColorRGB(0, 0, 0)
            pdf.setFont("Helvetica-Bold", 9)
            pdf.drawCentredString(x + cell_w / 2, qr_y - 17, _latin(rec.video_name)[:NAME_MAX])
            pdf.setFont("Helvetica", 9)
            pdf.drawCentredString(x + cell_w / 2, qr_y - 31, f"S.No: {rec.serial_number}")
            if pos == per_page - 1 and index != len(records) - 1:
                pdf.showPage()
            if progress:
                progress(index + 1, len(records))
        pdf.save()
        os.replace(tmp, pdf_path)
    except OSError as exc:
        raise storage_error_from_oserror(exc, "write the QR PDF") from exc
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    log.info("QR PDF written: %s (%d labels)", pdf_path, len(records))
    return pdf_path


def _latin(text: str) -> str:
    """Built-in PDF fonts only cover Latin-1; other characters print as '?'."""
    return text.encode("latin-1", "replace").decode("latin-1")
