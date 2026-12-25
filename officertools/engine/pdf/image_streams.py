"""Explicit raw-image stream matching inspired by original M3–M5 evidence.

The original callback hashes all candidate bytes. Its upstream can also generate
a new stream, so matching raw PDF streams is one explicit policy, not a claim
that the original always receives these bytes.
"""
import hashlib
import math

from officertools.engine.common import Job
from .document import open_pdf


def digest(data):
    return hashlib.md5(data, usedforsecurity=False).hexdigest()


def sample_digest(job):
    def positive_integer(key, label):
        try:
            value = job.number(key, 1)
            if not math.isfinite(value) or value < 1 or not value.is_integer():
                raise ValueError()
        except (TypeError, ValueError):
            raise ValueError(label + "须为从 1 开始的整数。") from None
        return int(value)

    page = positive_integer("sample-page", "样本 PDF 页码")
    index = positive_integer("sample-index", "样本图片序号")
    source = Job(job.tool, {"file": str(job.file("sample-pdf")),
                           "password": job.opt("sample-password")}, job.outdir,
                 cancel=job.cancel)
    with open_pdf(source) as doc:
        if page > len(doc):
            raise ValueError("样本 PDF 页码超出范围。")
        # Preserve enumeration order, but count each xref once on the page.
        images = list(dict.fromkeys(row[0] for row in doc[page - 1].get_images(full=True) if row[0]))
        if index > len(images):
            raise ValueError("样本页有 {} 个独立图片对象，样本图片序号超出范围。".format(len(images)))
        xref = images[index - 1]
        data = doc.xref_stream_raw(xref)
        if not data:
            raise ValueError("样本图片没有可读取的非空原始流。")
        value = digest(data)
        return value, ("样本 PDF 第 {} 页 · 图片序号 {} · 对象 {} · {} 字节 · MD5 {}；"
                       "匹配原始图片流，不比较坐标、矩阵、对象号或独立软蒙版。"
                       "原版上游是否生成其他流尚未核实。").format(page, index, xref, len(data), value)
