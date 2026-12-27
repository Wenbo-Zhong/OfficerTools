"""Repair a user-selected region of a simple scan, optionally restricted by ink color."""
from copy import copy
import re
import tempfile
from pathlib import Path

import fitz
from PIL import Image, ImageChops, ImageOps
from pypdf import PdfWriter
from pypdf.generic import ContentStream, DecodedStreamObject, DictionaryObject, NameObject

from officertools.engine.common import Result, run_cmd, safe_stem, unique
from officertools.engine.media.common import _ffmpeg
from .basic import _reader, _write, parse_ranges
from .document import open_pdf


def page_rectangles(raw, allowed):
    """Map zero-based page numbers to display-pixel rectangles. A bare box is legacy."""
    raw = raw.translate(str.maketrans("：；，", ":;,"))
    if ":" not in raw and ";" not in raw:
        return {}
    allowed = set(allowed)
    result = {}
    for item in raw.split(";"):
        parts = re.fullmatch(r"\s*([0-9]+)\s*:\s*([0-9]+(?:\s*,\s*[0-9]+){3})\s*", item)
        if not parts:
            raise ValueError("逐页修补请按 页码:左,上,宽,高 填写，每页一框，用分号分隔。")
        index = int(parts[1])-1
        if index not in allowed:
            raise ValueError(f"修补页码 {index+1} 不在选定页面范围内。")
        if index in result:
            raise ValueError(f"第 {index+1} 页的修补矩形重复。")
        box = tuple(int(v) for v in parts[2].split(","))
        if min(box) < 1:
            raise ValueError(f"第 {index+1} 页的修补矩形须留出背景，宽高须为正数。")
        result[index] = box
    return result


def _mask(job, image, rectangle=None):
    size = image.size
    color = job.opt("repair-color", "all")
    if color not in ("all", "red", "blue"):
        raise ValueError("扫描修补范围请选择 all、red 或 blue。")
    area = rectangle or job.opt("repair-rect")
    if area and job.opt("repair-mask"):
        raise ValueError("修补矩形和蒙版只能选一种。")
    if area:
        from officertools.engine.capture import parse_bbox
        try:
            x, y, w, h = rectangle if rectangle else parse_bbox(area)
        except (ValueError, RuntimeError) as exc:
            raise ValueError("请按左,上,宽,高填写矩形，宽高须为正数。") from exc
        if min(x, y) < 0 or x+w > size[0] or y+h > size[1]:
            raise ValueError("修补矩形超出扫描图片范围。")
        mask = Image.new("L", size)
        mask.paste(255, (x, y, x+w, y+h))
    elif job.opt("repair-mask"):
        with Image.open(job.file("repair-mask")) as source:
            if source.size != size or source.mode not in ("1", "L") or "transparency" in source.info:
                raise ValueError(f"请使用同尺寸 {size[0]}×{size[1]} 的黑白蒙版，白色为修补区。")
            mask = source.convert("L")
        if sum(mask.histogram()[1:255]):
            raise ValueError("蒙版只接受纯黑和纯白，请关闭抗锯齿。")
    else:
        raise ValueError("请指定修补矩形或提供黑白蒙版，无法自动判断被遮挡的内容。")
    bounds = mask.getbbox()
    if color != "all" and bounds:
        if image.mode != "RGB":
            return None
        # Never expand a color selection into adjacent lettering. Threshold
        # both chroma and brightness to exclude gray ink and dark JPEG fringes.
        red, green, blue = image.split()
        selected, other = (red, blue) if color == "red" else (blue, red)
        dominance = ImageChops.subtract(selected, ImageChops.lighter(green, other))
        mask = ImageChops.darker(mask, dominance.point(lambda d: 255 if d >= 32 else 0))
        mask = ImageChops.darker(mask, selected.point(lambda v: 255 if v >= 80 else 0))
        bounds = mask.getbbox()
        if not bounds:
            return None
    if not bounds or 0 in bounds[:2] or bounds[2] >= size[0] or bounds[3] >= size[1]:
        raise ValueError("修补区不能为空，四周须保留未选中的背景像素。")
    # Limit the radius of the local interpolation, including on supplied
    # masks. A long thin stroke is fine. A solid 128×128 hole is not.
    if min(bounds[2]-bounds[0], bounds[3]-bounds[1]) >= 128:
        solid = mask.crop(bounds)
        for step in (1, 2, 4, 8, 16, 32, 64):
            w, h = solid.size
            solid = ImageChops.darker(solid.crop((0, 0, w-step, h)), solid.crop((step, 0, w, h)))
            solid = ImageChops.darker(solid.crop((0, 0, w-step, h-step)), solid.crop((0, step, w-step, h)))
            if not solid.getbbox():
                break
        else:
            raise ValueError("连续修补范围过大，请缩小矩形，或用细致的黑白蒙版仅选中水印笔画。")
    return mask


def _repair(job, image, mask):
    # Restrict FFmpeg to fixed local names, and paste back only masked pixels.
    # The filter converts to subsampled YUV, which would otherwise change
    # even distant text and edge pixels on the page.
    x0, y0, x1, y1 = mask.getbbox()
    box = (max(0, x0-64), max(0, y0-64), min(image.width, x1+64), min(image.height, y1+64))
    patch = image.crop(box)
    stencil = mask.crop(box)
    pad = (0, 0, patch.width % 2, patch.height % 2)
    with tempfile.TemporaryDirectory(prefix="officertools-repair-") as temp:
        folder = Path(temp)
        ImageOps.expand(patch.convert("RGB"), pad, "white").save(folder/"source.png")
        ImageOps.expand(stencil, pad).save(folder/"mask.png")
        job.checkpoint()
        run_cmd([_ffmpeg(), "-nostdin", "-v", "error", "-i", "source.png", "-vf",
                 "removelogo=mask.png", "-frames:v", "1", "repaired.png"], cwd=temp)
        with Image.open(folder/"repaired.png") as output:
            if output.size != (patch.width+pad[2], patch.height+pad[3]):
                raise ValueError("修补结果尺寸不符，已停止导出。")
            patch.paste(output.convert(image.mode).crop((0, 0, *patch.size)), mask=stencil)
    return patch, box


def _check_placement(stream, name, is_image):
    """A reported bounding box alone does not prove the image was visible."""
    unsafe, saved, calls = False, [], 0
    if stream is None:
        raise ValueError("缺少扫描底图的绘制内容。")
    for args, op in stream.operations:
        if op == b"q":
            saved.append(unsafe)
        elif op == b"Q":
            if not saved:
                raise ValueError("扫描底图的图形状态不完整。")
            unsafe = saved.pop()
        elif (op in (b"W", b"W*", b"gs") or (op == b"Tr" and args and args[0] >= 4)
              or (op == b"cm" and not is_image and args != [1, 0, 0, 1, 0, 0])):
            unsafe = True
        elif op == b"BDC" and args and args[0] == "/OC":
            raise ValueError("暂不支持按图层显示的扫描底图。")
        elif op == b"Do" and args == [name]:
            if unsafe:
                raise ValueError("不支持带裁剪、嵌套变换或外部图形状态的扫描底图。")
            calls += 1
    if calls != 1 or saved:
        raise ValueError("扫描底图需要完整且唯一的绘制路径。")


def _image_path(original, entry):
    """Resolve a unique chain of page-sized, untransformed Form wrappers."""
    if not entry[-1]:
        # A direct image may have unrelated vector overlays in other Forms.
        objects = original["/Resources"]["/XObject"]
        names = [name for name in objects if getattr(objects.raw_get(name), "idnum", None) == entry[0]]
        if len(names) != 1:
            raise ValueError("扫描图片的引用不唯一。")
        _check_placement(original.get_contents(), names[0], True)
        return names, objects[names[0]]
    owner, path = original, []
    identity = [1, 0, 0, 1, 0, 0]
    # Compare PDF numbers within the same parser. MuPDF device rectangles
    # are single precision and can differ even for identical A4 boxes.
    bounds = list(original.mediabox)
    if bounds[:2] != [0, 0] or list(original.cropbox) != bounds or original.get("/UserUnit", 1) != 1:
        raise ValueError("嵌套扫描底图不支持偏移或已裁剪的页面。")
    for depth in range(9):
        resources = owner.get("/Resources")
        objects = resources.get_object().get("/XObject") if resources else None
        if not objects or len(objects.get_object()) != 1:
            raise ValueError("嵌套扫描底图需要唯一的图片引用路径。")
        objects = objects.get_object()
        name = next(iter(objects))
        child = objects[name]
        path.append(name)
        is_image = child.get("/Subtype") == "/Image"
        stream = original.get_contents() if not depth else ContentStream(owner, original.pdf)
        _check_placement(stream, name, is_image)
        if is_image:
            parent = getattr(owner.indirect_reference, "idnum", None) if depth else 0
            if (getattr(objects.raw_get(name), "idnum", None) != entry[0] or
                    parent != entry[-1]):
                raise ValueError("扫描图片与所在嵌套层的引用不一致。")
            return path, child
        if (child.get("/Subtype") != "/Form" or child.get("/BBox") != bounds
                or child.get("/Matrix", identity) != identity
                or any(k in child for k in ("/Group", "/OC", "/Ref", "/SMask"))):
            raise ValueError("仅支持与页面等大且不含透明组的普通扫描嵌套层。")
        owner = child
    raise ValueError("扫描图片嵌套超过 8 层。")


def _turn(image, clockwise):
    # Only page metadata rotates the displayed pixels. Never resample them.
    operation = {90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180,
                 270: Image.Transpose.ROTATE_90}.get(clockwise % 360)
    return image.transpose(operation) if operation is not None else image


def _scan(page, original, *, displayed=False):
    entries = page.get_images(full=True)
    uses = page.get_image_info(xrefs=True)
    rotation = original.get("/Rotate", 0)
    if hasattr(rotation, "get_object"):
        rotation = rotation.get_object()
    # MuPDF reports the image matrix before /Rotate, but page.rect after it.
    unrotated = page.rect * page.derotation_matrix
    if (not isinstance(rotation, int) or rotation % 90 or rotation % 360 != page.rotation
            or (page.rotation and not displayed) or len(entries) != 1 or len(uses) != 1
            or entries[0][1] or not entries[0][0] or entries[0][0] != uses[0]["xref"]
            or any(abs(a-b) > .05 for a, b in zip(uses[0]["transform"],
                                                   (unrotated.width, 0, 0, unrotated.height, 0, 0)))):
        raise ValueError("仅支持整页单张、未翻转的独立扫描底图。页面有旋转时请使用逐页框选。")
    path, obj = _image_path(original, entries[0])
    mode = {"/DeviceGray": "L", "/DeviceRGB": "RGB"}.get(str(obj.get("/ColorSpace")))
    if (not mode or obj.get("/BitsPerComponent") != 8 or
            any(k in obj for k in ("/Decode", "/ImageMask", "/Mask", "/SMask", "/SMaskInData", "/OC"))):
        raise ValueError("仅支持不带蒙版的 8 位灰度或 RGB 扫描底图。")
    pix = fitz.Pixmap(page.parent, entries[0][0])
    if pix.alpha or pix.n != len(mode):
        raise ValueError("扫描图片颜色通道不受支持。")
    image = Image.frombytes(mode, (pix.width, pix.height), pix.samples)
    return path, _turn(image, page.rotation) if displayed else image


def _replace(writer, page, path, image):
    # Copy the whole reference path, leaving other pages' shared Forms intact.
    owner = page
    for name in path:
        resources = DictionaryObject(owner["/Resources"])
        objects = DictionaryObject(resources["/XObject"])
        resources[NameObject("/XObject")] = objects
        owner[NameObject("/Resources")] = resources
        original = objects[name]
        if original.get("/Subtype") == "/Form":
            owner = copy(original)
            owner.indirect_reference = None
            objects[name] = writer._add_object(owner)
    replacement = DecodedStreamObject()
    for key in ("/Type", "/Subtype", "/Width", "/Height", "/BitsPerComponent", "/ColorSpace",
                "/Interpolate", "/Intent"):
        if key in original:
            replacement[NameObject(key)] = original[key]
    replacement.set_data(image.tobytes())
    objects[name] = writer._add_object(replacement.flate_encode())


class RepairPages:
    """Keep only the active scan decoded while navigating the page picker."""

    def __init__(self, job):
        self.reader = _reader(job.file(), job.opt("password"))
        if not self.reader.pages:
            raise ValueError("PDF 中没有可选页面。")
        self.pages = list(dict.fromkeys(parse_ranges(job.opt("ranges"), len(self.reader.pages))))
        self.boxes = page_rectangles(job.opt("repair-rect"), self.pages)
        self.doc = open_pdf(job)

    def read(self, index, *, displayed=True):
        if index not in self.pages:
            raise ValueError("页码不在所选范围内。")
        page = self.doc[index]
        _, image = _scan(page, self.reader.pages[index], displayed=displayed)
        return image, page.rotation

    def close(self):
        if not self.doc.is_closed:
            self.doc.close()


def selection_image(job):
    """Use exactly the same coordinates and eligibility checks as export."""
    source = RepairPages(job)
    try:
        index = next(iter(source.boxes), source.pages[0])
        image, _ = source.read(index, displayed=bool(source.boxes))
        return index + 1, image
    finally:
        source.close()


def repair_scans(job):
    reader = _reader(job.file(), job.opt("password"))
    selected = set(parse_ranges(job.opt("ranges"), len(reader.pages)))
    rectangles = page_rectangles(job.opt("repair-rect"), selected)
    if rectangles:
        selected = set(rectangles)
    preview = not job.opt("preview") or job.flag("preview")
    writer = PdfWriter()
    if not preview:
        # Page-by-page copying drops catalog state, including which layers
        # must stay hidden on unselected pages, links and bookmarks.
        job.checkpoint()
        writer.clone_document_from_reader(reader)
    outputs = []
    skipped = []
    changed = 0
    filtered = job.opt("repair-color", "all") != "all"
    stem = safe_stem(job.file())
    with open_pdf(job) as doc:
        for index, page in enumerate(reader.pages):
            job.checkpoint(index * 100 / len(reader.pages))
            if index not in selected:
                continue
            try:
                image_path, image = _scan(doc[index], page, displayed=bool(rectangles))
                mask = _mask(job, image, rectangles.get(index))
                if mask is None:
                    skipped.append(str(index+1))
                    continue
                patch, box = _repair(job, image, mask)
                changed += 1
            except ValueError as exc:
                raise ValueError(f"第 {index+1} 页无法修补。{exc}") from exc
            job.checkpoint()
            if preview:
                pair = Image.new(image.mode, (2 * patch.width, patch.height))
                pair.paste(image.crop(box))
                pair.paste(patch, (patch.width, 0))
                path = unique(job.outdir / f"{stem}_repair_preview_{index+1}.png")
                pair.save(path)
                outputs.append(path)
                if filtered:
                    stencil = unique(job.outdir / f"{stem}_repair_mask_{index+1}.png")
                    mask.save(stencil)
                    outputs.append(stencil)
            else:
                image.paste(patch, box)
                _replace(writer, writer.pages[index], image_path, _turn(image, -doc[index].rotation))
    if not changed:
        return Result("选定页的修补区域内没有匹配颜色，未修改或导出 PDF。", [])
    if not preview:
        job.checkpoint()
        outputs.append(_write(writer, unique(job.outdir / (stem + "_repaired.pdf"))))
    detail = "仅预览，左侧为原图，右侧为近似修补。" if preview else "已另存修补后的 PDF。"
    if rectangles:
        detail += f"已按页指定 {len(rectangles)} 个选区，未框选的页面保持原样。"
    if filtered:
        detail += f"{changed} 页命中颜色。"
        if preview:
            detail += "黑白蒙版的白色部分为实际修补范围，请检查是否包含同色正文。"
        if skipped:
            detail += "未找到指定颜色，已跳过第 " + "、".join(skipped) + " 页。"
    return Result(detail + "原文件保留。选区内仅推算背景，不能还原遮挡的内容或用于脱敏。", outputs)
