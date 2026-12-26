"""Scan operations."""
from __future__ import annotations

import io
import os
import shutil
import tempfile
from pathlib import Path
import fitz
from PIL import Image
from pypdf import PdfReader, PdfWriter, Transformation
from officertools.engine.common import Result, safe_stem, unique
from officertools.engine.image_frames import read_frame as read_tiff_frame
from officertools.engine.pdf.basic import _reader, _write, parse_ranges
from .analysis import scan_orientation, estimate_angle, otsu, page_angles
from .document import open_pdf, page_image

def crop_preserved(page, box, image_size):
    """Change the visible PDF box while keeping original objects and links."""
    from pypdf.generic import NameObject, RectangleObject
    x0, y0, x1, y1 = box
    width, height = image_size
    original = page.cropbox
    # The raster is in the page's displayed orientation. Translate its
    # normalized corners back to PDF coordinates without flattening /Rotate.
    def pdf_corner(x, y):
        u, v = x/width, y/height
        return {0: (u, 1-v), 90: (v, u), 180: (1-u, v), 270: (1-v, 1-u)}[page.rotation % 360]

    a, b = pdf_corner(x0, y0), pdf_corner(x1, y1)
    left, bottom = float(original.left), float(original.bottom)
    sx, sy = float(original.width), float(original.height)
    page[NameObject("/CropBox")] = RectangleObject((
        left+min(a[0], b[0])*sx, bottom+min(a[1], b[1])*sy,
        left+max(a[0], b[0])*sx, bottom+max(a[1], b[1])*sy))


def render_preserved(page, dpi):
    writer, stream = PdfWriter(), io.BytesIO()
    writer.add_page(page)
    writer.write(stream)
    with fitz.open(stream=stream.getvalue(), filetype="pdf") as document:
        return page_image(document[0], dpi)


class BlankScanPage(ValueError):
    """Every page in a scan operation was skipped as blank."""


def rotate_preserved(page, angle):
    """Expand the visible page and transform annotation rectangles with its content."""
    from pypdf.generic import ArrayObject, FloatObject, NameObject, RectangleObject

    # Include the existing /Rotate in the same transform, including annotations.
    transform = Transformation().rotate(angle - page.rotation)
    box = page.cropbox
    points = [transform.apply_on(point) for point in
              ((box.left, box.bottom), (box.right, box.bottom), (box.right, box.top), (box.left, box.top))]
    left, bottom = min(p[0] for p in points), min(p[1] for p in points)
    right, top = max(p[0] for p in points), max(p[1] for p in points)
    transform = transform.translate(-left, -bottom)
    page.rotation = 0
    page.add_transformation(transform)
    for key in ("/MediaBox", "/CropBox", "/BleedBox", "/TrimBox", "/ArtBox"):
        if key in page or key in ("/MediaBox", "/CropBox"):
            page[NameObject(key)] = RectangleObject((0, 0, right-left, top-bottom))
    for ref in page.get("/Annots", []):
        annotation = ref.get_object()
        if "/Rect" in annotation:
            rect = annotation["/Rect"]
            corners = [transform.apply_on(point) for point in
                       ((rect[0], rect[1]), (rect[2], rect[1]), (rect[2], rect[3]), (rect[0], rect[3]))]
            annotation[NameObject("/Rect")] = RectangleObject((
                min(p[0] for p in corners), min(p[1] for p in corners),
                max(p[0] for p in corners), max(p[1] for p in corners)))
        if "/QuadPoints" in annotation:
            values = annotation["/QuadPoints"]
            annotation[NameObject("/QuadPoints")] = ArrayObject([
                FloatObject(value) for i in range(0, len(values), 2)
                for value in transform.apply_on((values[i], values[i+1]))])


def publish_scan(job, path, dest, revision):
    if not job.flag("replace-original"):
        return [dest], "原文件保留"
    backup_dir = Path(job.opt("backup-dir")) if job.opt("backup-dir") else path.parent / "OfficerTools备份"
    if backup_dir.resolve() == path.parent.resolve():
        raise ValueError("备份目录必须与原文件目录分开。处理结果已保存在输出目录。")
    backup_dir.mkdir(parents=True, exist_ok=True)
    if (path.stat().st_size, path.stat().st_mtime_ns) != revision:
        raise OSError("原文件在处理期间已变化，未覆盖。处理结果已保存在输出目录。")
    backup = unique(backup_dir / path.name)
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".officertools-") as folder:
        staged = Path(folder) / path.name
        shutil.copy2(dest, staged)
        shutil.copy2(path, backup)
        if (path.stat().st_size, path.stat().st_mtime_ns) != revision:
            raise OSError("原文件在备份期间已变化，未覆盖。")
        job.checkpoint()
        os.replace(staged, path)
    return [path, backup], "已覆盖原文件，原件已备份到 " + str(backup)


def scan_process(job, *, preview_page=None):
    from officertools.engine.scan_geometry import SMALL_ANGLE, midline_sample, midline_size, centered_box, content_box
    from officertools.engine.scan_preprocess import visible_image
    path = job.file()
    info = path.stat()
    revision = (info.st_size, info.st_mtime_ns)
    dpi = max(72, min(600, int(job.number("dpi", 200))))
    is_tiff = path.suffix.lower() in (".tif", ".tiff")
    source = Image.open(path) if is_tiff else open_pdf(job)
    count = getattr(source, "n_frames", 1) if is_tiff else len(source)
    writer, frames, log = PdfWriter(), [], []
    scan_color = job.opt("scan-color", "original")
    removed = 0
    if preview_page is not None and not 0 <= preview_page < count:
        source.close()
        raise ValueError("页码超出文件范围。")
    indexes = range(count) if preview_page is None else (preview_page,)
    try:
        chosen = set(parse_ranges(job.opt("ranges"), count))
        if job.tool == "pdf-deskew":
            turns = page_angles(job.opt("page-rotations"), count, quarter_turns=True)
            skews = page_angles(job.opt("page-skew"), count)
        reader = None if is_tiff else _reader(path, job.opt("password"))
        for n in indexes:
            job.checkpoint(n * 100 / count, "第 {} / {} 页".format(n + 1, count))
            if is_tiff:
                image = read_tiff_frame(source, n)
            else:
                image = page_image(source[n], dpi) if n in chosen else None
            if n not in chosen:
                if is_tiff:
                    frames.append(image)
                else:
                    writer.add_page(reader.pages[n])
                continue
            if image.mode == "P" and "transparency" in image.info:
                image = image.convert("RGBA")
            elif is_tiff and image.mode not in ("RGB", "L", "RGBA", "LA", "P", "1"):
                # Retain the existing conversion for other selected TIFF modes;
                # unselected high-depth frames above keep their original data.
                image = image.convert("RGB")
            image_objects = (not is_tiff and job.tool == "pdf-deskew"
                             and job.opt("mode", "preserve") == "images")
            if not image_objects and min(image.size) < job.number("min-edge", 0):
                if is_tiff:
                    frames.append(image)
                else:
                    writer.add_page(reader.pages[n])
                continue
            if job.flag("drop-blank"):
                histogram = visible_image(image).convert("L").histogram()
                if sum(histogram[:235]) <= image.width * image.height * .0005:
                    removed += 1
                    continue
            if image_objects:
                from officertools.engine.scan_pdf_images import deskew_images
                page = writer.add_page(reader.pages[n])
                log.extend(deskew_images(page, writer, job, n+1, estimate_angle, scan_orientation, otsu,
                                         turn=turns.get(n), angle=skews.get(n)))
                continue
            angle = 0
            if job.tool == "pdf-deskew":
                orientation = 0
                if n in turns or job.flag("auto-orient") or job.opt("orientation-rotate", "0") != "0":
                    orientation, message = scan_orientation(visible_image(image), job, turns.get(n))
                    log.append("第 {} 页：{}".format(n + 1, message))
                    if orientation:
                        image = image.rotate(orientation, expand=True, fillcolor="white")
                if n in skews:
                    skew = skews[n]
                    log.append(f"第 {n+1} 页：逐页指定纠偏 {skew:.1f}°，跳过估角")
                else:
                    visible = visible_image(image)
                    sample = midline_sample(visible) if job.flag("midline") else visible
                    skew = estimate_angle(sample, job.number("max-angle", 10), job.checkpoint,
                                          job.opt("deskew-method", "hough"), trim_sample=not job.flag("midline"))
                if abs(skew) <= SMALL_ANGLE:
                    skew = 0
                angle = skew + orientation
                log.append("第 {} 页：校正角度 {:.1f}°".format(n + 1, angle))
                # At +/-45 the inverse bounds are singular. The historical
                # width-first search can reduce a square to a one-pixel strip.
                ambiguous = n in skews and abs(skew) == 45
                target = (midline_size(*image.size, skew, job.checkpoint)
                          if job.flag("crop-pages") and skew and not ambiguous else None)
                if job.flag("crop-pages") and skew:
                    detail = ("指定 45° 的裁剪尺寸不唯一，保留普通旋转" if ambiguous else
                              "页面裁剪目标 {}×{}".format(*target) if target else "页面裁剪尺寸无解，保留普通旋转")
                    log.append("第 {} 页：{}".format(n+1, detail))
                if (not is_tiff and scan_color == "original"
                        and job.opt("mode", "preserve") == "preserve"):
                    page = reader.pages[n]
                    if angle:
                        rotate_preserved(page, angle)
                    if target or job.flag("trim"):
                        rendered = render_preserved(page, dpi)
                        if target:
                            region = centered_box(rendered.size, target)
                            crop_preserved(page, region, rendered.size)
                            rendered = rendered.crop(region)
                        if job.flag("trim"):
                            crop_preserved(page, content_box(rendered, max(0, int(job.number("margin", 12)))), rendered.size)
                    writer.add_page(page)
                    continue
                interpolation = {"fast": "fast", "nearest": Image.Resampling.NEAREST, "bilinear": Image.Resampling.BILINEAR,
                                 "bicubic": Image.Resampling.BICUBIC}.get(job.opt("interpolation", "bicubic"))
                if interpolation is None:
                    raise ValueError("请选择有效的旋转插值方式。")
                if skew:
                    from officertools.engine.scan_rotation import rotate_scan
                    from officertools.engine.scan_shear import rotate_crop_scan
                    from officertools.engine.scan_encoding import rotation_fill
                    image = (rotate_crop_scan(image, skew, job.checkpoint, fill=rotation_fill(job)) if target else
                             rotate_scan(image, skew, interpolation, job.checkpoint, fill=rotation_fill(job)))
                if target:
                    image = image.crop(centered_box(image.size, target))
                if scan_color == "gray":
                    image = image.convert("L")
                elif scan_color == "mono":
                    gray = image.convert("L")
                    threshold = otsu(gray)
                    image = gray.point(lambda p: 255 if p > threshold else 0, mode="1")
            else:
                gray = image.convert("L")
                mode = job.opt("bw-mode", "auto")
                if mode == "gray":
                    image = gray
                elif mode == "dither":
                    image = gray.convert("1", dither=Image.Dither.FLOYDSTEINBERG)
                else:
                    threshold = otsu(gray) if mode == "auto" else int(job.number("threshold", 160))
                    if not 0 <= threshold <= 255:
                        raise RuntimeError("阈值必须在 0 到 255 之间。")
                    image = gray.point(lambda p: 255 if p > threshold else 0, mode="1")
            if job.flag("trim"):
                image = image.crop(content_box(visible_image(image), max(0, int(job.number("margin", 12)))))
            if is_tiff:
                frames.append(image)
            else:
                blob = io.BytesIO()
                image.save(blob, format="PDF", resolution=dpi, quality=max(10, min(100, int(job.number("quality", 92)))))
                blob.seek(0)
                writer.add_page(PdfReader(blob).pages[0])
        dest = unique(job.outdir / (safe_stem(path) + ("_deskew" if job.tool == "pdf-deskew" else "_bw") + (".tiff" if is_tiff else ".pdf")))
        if removed == len(indexes):
            raise BlankScanPage("所有页面都被判定为空白，未生成输出。")
        if is_tiff:
            frames[0].save(dest, save_all=True, append_images=frames[1:], compression="tiff_lzw", dpi=(dpi,dpi))
        else:
            _write(writer, dest)
    finally:
        source.close()
    outputs, disposition = publish_scan(job, path, dest, revision) if preview_page is None else ([dest], "仅预览")
    return Result("已处理 {} 页，跳过 {} 个空白页，{}。\n".format(len(chosen), removed, disposition) + "\n".join(log), outputs)


def scan_preview(job, page_number):
    """Render the selected input page and the actual single-page export."""
    from officertools.engine.scan_preprocess import visible_image

    index = page_number - 1
    path = job.file()
    is_tiff = path.suffix.lower() in (".tif", ".tiff")
    with (Image.open(path) if is_tiff else open_pdf(job)) as source:
        count = source.n_frames if is_tiff else len(source)
        if not 0 <= index < count:
            raise ValueError("请输入 1 到 {} 之间的页码。".format(count))
        if is_tiff:
            before = visible_image(read_tiff_frame(source, index))
        else:
            before = page_image(source[index], 110)
        before.thumbnail((700, 800))
    try:
        result = scan_process(job, preview_page=index)
    except BlankScanPage:
        return before, None, "此页被判定为空白，批量输出时会跳过。"
    with (Image.open(result.files[0]) if is_tiff else fitz.open(result.files[0])) as source:
        after = visible_image(read_tiff_frame(source, 0)) if is_tiff else page_image(source[0], 110)
        after.thumbnail((700, 800))
    if index not in parse_ranges(job.opt("ranges"), count):
        message = "此页不在处理范围内，批量输出时会原样保留。"
    else:
        details = [line for line in result.message.splitlines()
                   if line.startswith(f"第 {page_number} 页") and ("°" in line or "保留原朝向" in line)]
        message = "\n".join(details) or "此页保留原样，请检查短边过滤设置。"
    return before, after, message
