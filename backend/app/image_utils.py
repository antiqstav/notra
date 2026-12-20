"""Convert uploaded photos/images (.png, .jpg, .jpeg, .webp, .heic) into 1-page PDFs for OCR & viewing."""
import io
from pathlib import Path
import platform
import subprocess
import tempfile

import fitz  # PyMuPDF
from PIL import Image, ImageOps

IMAGE_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "heic"}


def is_image_filename(filename: str) -> bool:
    ext = Path(filename).suffix.lower().lstrip(".")
    return ext in IMAGE_EXTENSIONS


def convert_image_bytes_to_pdf(content: bytes, filename: str) -> bytes:
    """
    Convert an image (including EXIF-rotated phone photos and macOS .heic) into a clean
    single-page PDF so it renders in Notra's PDF viewer and runs Apple Vision OCR automatically.
    """
    ext = Path(filename).suffix.lower().lstrip(".")
    img_bytes = content

    if ext == "heic":
        if platform.system() == "Darwin" and Path("/usr/bin/sips").is_file():
            with tempfile.TemporaryDirectory() as tmpdir:
                src = Path(tmpdir) / "input.heic"
                dst = Path(tmpdir) / "output.png"
                src.write_bytes(content)
                proc = subprocess.run(
                    ["/usr/bin/sips", "-s", "format", "png", str(src), "--out", str(dst)],
                    capture_output=True,
                    check=False,
                )
                if proc.returncode != 0 or not dst.is_file():
                    raise ValueError("Could not convert HEIC image on this system.")
                img_bytes = dst.read_bytes()
        else:
            raise ValueError("HEIC image conversion requires macOS.")

    try:
        with Image.open(io.BytesIO(img_bytes)) as im:
            im = ImageOps.exif_transpose(im)
            if im.mode not in ("RGB", "L"):
                im = im.convert("RGB")
            w, h = im.size
            png_buf = io.BytesIO()
            im.save(png_buf, format="PNG")
            png_bytes = png_buf.getvalue()
    except Exception as exc:
        raise ValueError(f"Could not read image '{filename}': {exc}") from exc

    # Fit image proportionally onto a readable page (~612pt wide)
    target_w = 612.0
    scale = target_w / max(1, w)
    page_w = target_w
    page_h = max(200.0, h * scale)

    pdf = fitz.open()
    page = pdf.new_page(width=page_w, height=page_h)
    page.insert_image(fitz.Rect(0, 0, page_w, page_h), stream=png_bytes)
    pdf_bytes = pdf.tobytes()
    pdf.close()
    return pdf_bytes
