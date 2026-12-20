import logging
from pathlib import Path
import platform
import subprocess
import tempfile

import fitz  # PyMuPDF

logger = logging.getLogger("notra.ocr")

_OCR_BINARY = Path(__file__).resolve().parent / "notra-vision-ocr"


def is_vision_ocr_available() -> bool:
    return platform.system() == "Darwin" and _OCR_BINARY.is_file()


def ocr_pdf_page(page: fitz.Page, dpi: int = 200) -> str | None:
    """
    Render a PDF page to a temporary PNG and run native macOS Apple Vision OCR.
    Returns extracted text if successful, or None if unavailable/empty.
    """
    if not is_vision_ocr_available():
        return None

    try:
        pix = page.get_pixmap(dpi=dpi, alpha=False)
        with tempfile.NamedTemporaryFile(suffix=".png", delete=True) as tmp:
            pix.save(tmp.name)
            proc = subprocess.run(
                [str(_OCR_BINARY), tmp.name],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            if proc.returncode != 0:
                logger.warning("Apple Vision OCR exited %s: %s", proc.returncode, proc.stderr.strip())
                return None
            out = proc.stdout.strip()
            return out if out else None
    except Exception as exc:
        logger.warning("Apple Vision OCR failed: %s", exc)
        return None
