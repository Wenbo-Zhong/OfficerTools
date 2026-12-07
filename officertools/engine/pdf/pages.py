"""Pages operations."""
from __future__ import annotations

import math
import fitz
from pypdf import PdfWriter
from officertools.engine.common import Result, safe_stem
from officertools.engine.pdf.basic import _reader, _write, parse_ranges
from .document import open_pdf

def page_master(job):
    reader = _reader(job.file(), job.opt("password"))
    order = job.opt("order") or "1-{}".format(len(reader.pages))
    writer = PdfWriter()
    for token in order.replace("，", ",").split(","):
        if token.strip().lower() in ("blank", "空白", "0"):
            p = reader.pages[0]
            writer.add_blank_page(width=float(p.mediabox.width),height=float(p.mediabox.height))
        else:
            for i in parse_ranges(token, len(reader.pages)):
                writer.add_page(reader.pages[i])
    dest = job.outdir / (safe_stem(job.file())+"_reordered.pdf")
    return Result("已编排 {} 页。".format(len(writer.pages)), [_write(writer,dest)])


def page_cut(job):
    reader = _reader(job.file(), job.opt("password"))
    rows, cols = int(job.number("rows",2)), int(job.number("cols",1))
    if not (1 <= rows <= 20 and 1 <= cols <= 20):
        raise RuntimeError("行列数需在 1 到 20 之间。")
    writer = PdfWriter()
    chosen = set(parse_ranges(job.opt("ranges"),len(reader.pages)))
    import copy
    for n,page in enumerate(reader.pages):
        job.checkpoint(n*100/len(reader.pages))
        if n not in chosen:
            writer.add_page(page)
            continue
        page.transfer_rotation_to_content()
        b=page.mediabox
        for row in range(rows):
            for col in range(cols):
                new=copy.deepcopy(page)
                from pypdf.generic import RectangleObject
                box=RectangleObject((float(b.left)+b.width*col/cols, float(b.top)-b.height*(row+1)/rows,
                                     float(b.left)+b.width*(col+1)/cols,float(b.top)-b.height*row/rows))
                new.mediabox=box
                new.cropbox=box
                writer.add_page(new)
    return Result("已切成 {} 页。".format(len(writer.pages)),[_write(writer,job.outdir/(safe_stem(job.file())+"_cut.pdf"))])


def add_links(job):
    from PIL import ImageColor
    with open_pdf(job) as doc:
        values=[float(v.strip()) for v in job.opt("rect","36,36,250,90").split(",")]
        if len(values)!=4 or values[2]<=values[0] or values[3]<=values[1]:
            raise RuntimeError("链接区域格式：左,上,右,下，单位为点。")
        url=job.opt("url")
        kind = job.opt("link-kind", "url")
        if kind == "url" and not url:
            raise RuntimeError("请输入链接地址。")
        target = int(job.number("target-page", 1)) - 1
        if kind not in ("url", "page") or (kind == "page" and not 0 <= target < len(doc)):
            raise ValueError("链接类型或目标页码无效。")
        width = job.number("border-width", 0)
        if not math.isfinite(width) or not 0 <= width <= 20:
            raise ValueError("链接边框宽度需在 0 到 20 点之间。")
        colors = tuple(value/255 for value in ImageColor.getrgb(job.opt("border-color", "#0000ff")))
        styles = {"solid": "S", "dashed": "D", "underline": "U", "inset": "I", "beveled": "B"}
        style = styles.get(job.opt("border-style", "solid"))
        if style is None:
            raise ValueError("请选择有效的链接边框样式。")
        for i in parse_ranges(job.opt("ranges"),len(doc)):
            job.checkpoint()
            page = doc[i]
            visible = fitz.Rect(values)
            if visible.is_infinite or visible.is_empty or not page.rect.contains(visible):
                raise ValueError("链接矩形必须位于第 {} 页的可见范围内。".format(i+1))
            link = {"from": visible * page.derotation_matrix}
            link.update({"kind": fitz.LINK_URI, "uri": url} if kind == "url" else
                        {"kind": fitz.LINK_GOTO, "page": target, "to": fitz.Point(0, 0)})
            existing = {item["xref"] for item in page.get_links()}
            page.insert_link(link)
            page = doc.reload_page(page)
            xref = next(item["xref"] for item in page.get_links() if item["xref"] not in existing)
            doc.xref_set_key(xref, "C", "[{}]".format(" ".join(str(value) for value in colors)))
            doc.xref_set_key(xref, "BS", "<< /W {} /S /{}{} >>".format(width, style, " /D [3 2]" if style == "D" else ""))
            doc.xref_set_key(xref, "H", "/I")
        dest=job.outdir/(safe_stem(job.file())+"_links.pdf")
        doc.save(str(dest),garbage=4,deflate=True)
    return Result("已添加可点击链接。",[dest])
