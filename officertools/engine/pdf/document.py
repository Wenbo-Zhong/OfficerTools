"""Document operations."""
from __future__ import annotations

import fitz
from PIL import Image


def open_pdf(job):
    doc = fitz.open(str(job.file()))
    if doc.needs_pass and not doc.authenticate(job.opt("password")):
        doc.close()
        raise RuntimeError("请输入正确的 PDF 打开密码。")
    return doc


def page_image(page, dpi):
    pix = page.get_pixmap(dpi=dpi, alpha=False)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
