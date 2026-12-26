"""Shared image numbering and sample matching for the watermark picker and CLI."""
from __future__ import annotations

import hashlib
import re

import fitz
from PIL import Image

from officertools.engine.common import Job
from .document import open_pdf


def digest(data):
    # Compatibility identifier for a PDF stream, never a security check.
    return hashlib.md5(data, usedforsecurity=False).hexdigest()


def page_images(page):
    """Number independent objects once, including images inside Form XObjects."""
    seen = set()
    result = []
    for entry in page.get_images(full=True):
        xref = entry[0]
        if xref and xref not in seen:
            result.append(entry[:4])  # image xref, mask xref, width, height
            seen.add(xref)
    return result


def sample_number(raw):
    # Single-value form fields in saved jobs may contain e.g. "1.0".
    value = raw.strip()
    if not re.fullmatch(r"[0-9]+(?:\.0+)?", value) or int(value.partition(".")[0]) < 1:
        raise ValueError("样本页码与图片序号须为从 1 开始的整数。")
    return int(value.partition(".")[0])


def sample_selection(page, indexes):
    """Accept legacy single indices, comma-separated indices and page:index."""
    default = sample_number(page)
    pairs = {}
    for token in indexes.replace("，", ",").replace("：", ":").split(","):
        first, colon, second = token.partition(":")
        pair = (sample_number(first), sample_number(second)) if colon else (default, sample_number(first))
        pairs[pair] = None
    return list(pairs)


def stream_key(doc, xref, mask, match_mask):
    raw = doc.xref_stream_raw(xref)
    if not raw:
        return None, 0
    mask_digest = None
    if match_mask and mask:
        alpha = doc.xref_stream_raw(mask)
        if not alpha:
            return None, len(raw)
        mask_digest = digest(alpha)
    return (digest(raw), mask_digest), len(raw)


def sample_keys(job):
    pairs = sample_selection(job.opt("sample-page", "1"), job.opt("sample-index", "1"))
    source = Job(job.tool, {"file": str(job.file("sample-pdf")),
                           "password": job.opt("sample-password")}, job.outdir,
                 cancel=job.cancel)
    match_mask = job.flag("match-mask")
    pixel_mode = job.opt("match") in ("pdf-exact", "pdf-similar")
    pixels = 0
    keys, pages, log = {}, {}, []
    with open_pdf(source) as doc:
        for page, index in pairs:
            job.checkpoint()
            if page > len(doc):
                raise ValueError("样本 PDF 页码 {} 超出范围。".format(page))
            if page not in pages:
                pages[page] = page_images(doc[page-1])
            images = pages[page]
            if index > len(images):
                raise ValueError("样本第 {} 页有 {} 个独立图片对象，图片序号 {} 超出范围。".format(
                    page, len(images), index))
            xref, mask, width, height = images[index-1]
            label = "{}:{}".format(page, index)
            if pixel_mode:
                if xref not in keys:
                    pixels += width * height
                    if pixels > 64_000_000:
                        raise ValueError("选中的样本图片过大，请分批选择或改用原始流匹配。")
                    keys[xref] = (label, sample_pixels(doc, xref, mask, match_mask))
                log.append("样本 {} · 对象 {} · {}×{} · 解码像素".format(label, xref, width, height))
                continue
            key, size = stream_key(doc, xref, mask, match_mask)
            if not key:
                raise ValueError("样本第 {} 页图片 {} 没有可读取的非空原始流。".format(page, index))
            keys.setdefault(key, []).append(label)
            log.append("样本 {} · 对象 {} · {}×{} · {} 字节 · MD5 {}{}".format(
                label, xref, width, height, size, key[0],
                " · 软蒙版 " + (key[1] or "无") if match_mask else ""))
    if pixel_mode:
        log.append("共 {} 个样本，按解码后的图片匹配。{}".format(
            len(pairs), "核对透明度。" if match_mask else "忽略独立软蒙版。"))
        return list(keys.values()), log
    log.append("共 {} 个样本，{} 种匹配内容。按原始图片流匹配，不比较坐标、矩阵或对象号。{}".format(
        len(pairs), len(keys), "同时核对独立软蒙版。" if match_mask else "忽略独立软蒙版。"))
    return keys, log


def sample_pixels(doc, xref, mask, match_mask):
    image = decoded_image(doc, xref, mask if match_mask else 0)
    if not match_mask:
        image.putalpha(255)
    return image


def decoded_image(doc, xref, mask):
    """Keep straight RGB values. Combining pixmaps first premultiplies alpha."""
    pix = fitz.Pixmap(doc, xref)
    if pix.colorspace and pix.colorspace.n != 3:
        pix = fitz.Pixmap(fitz.csRGB, pix)
    if not pix.colorspace:
        raise ValueError("此图片是独立模板蒙版，无法直接读取颜色。")
    image = Image.frombytes("RGBA" if pix.alpha else "RGB", (pix.width, pix.height), pix.samples)
    if mask:
        alpha = fitz.Pixmap(doc, mask)
        if alpha.n != 1:
            raise ValueError("不支持此 PDF 的多通道图片蒙版。")
        channel = Image.frombytes("L", (alpha.width, alpha.height), alpha.samples)
        if channel.size != image.size:
            channel = channel.resize(image.size, Image.Resampling.BILINEAR)
        image.putalpha(channel)
    return image.convert("RGBA")
