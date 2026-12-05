"""Deskew PDF image objects while retaining their original drawing matrices."""
from PIL import Image
from pypdf.generic import NameObject

from .scan_geometry import SMALL_ANGLE, centered_box, content_box, midline_sample, midline_size
from .scan_rotation import rotate_scan
from .scan_shear import rotate_crop_scan
from .scan_encoding import replace_scan_image, rotation_fill


def _visible_image(image):
    if image.mode in ("RGBA", "LA"):
        background = Image.new("RGB", image.size, "white")
        background.paste(image.convert("RGB"), mask=image.getchannel("A"))
        return background
    return image.convert("RGB")


def deskew_images(page, writer, job, page_number, estimate, orient, otsu):
    background = rotation_fill(job)
    interpolation = {"fast": "fast", "nearest": Image.Resampling.NEAREST,
                     "bilinear": Image.Resampling.BILINEAR,
                     "bicubic": Image.Resampling.BICUBIC}.get(job.opt("interpolation", "bicubic"))
    if interpolation is None:
        raise ValueError("请选择有效的旋转插值方式。")
    color = job.opt("scan-color", "original")
    if color not in ("original", "gray", "mono"):
        raise ValueError("请选择原色、灰度或黑白。")
    changed, seen, aliases, messages = [], set(), {}, []
    records = list(page.images.items())
    for key, record in records:
        if record.indirect_reference is not None:
            reference = record.indirect_reference
            aliases.setdefault((reference.idnum, reference.generation), []).append(key)
    for key, record in records:
        job.checkpoint()
        label = "第 {} 页图片 {}".format(page_number, record.name)
        reference = record.indirect_reference
        if reference is None:
            messages.append(label + "：内联图片暂不支持独立写回，保留原对象")
            continue
        identity = reference.idnum, reference.generation
        if identity in seen:
            continue
        seen.add(identity)
        if reference.get_object().get("/ImageMask"):
            messages.append(label + "：模板蒙版不是扫描图片，保留原对象")
            continue
        if record.image is None:
            messages.append(label + "：无法解码，保留原对象")
            continue
        image = record.image.copy()
        if min(image.size) < job.number("min-edge", 0):
            messages.append(label + "：短边小于过滤值，保留原对象")
            continue
        if image.mode == "P" and "transparency" in image.info:
            image = image.convert("RGBA")
        fill = ((255, 255, 255, 0) if image.mode == "RGBA" else
                (255, 0) if image.mode == "LA" else "white")
        orientation = 0
        if job.flag("auto-orient"):
            orientation, message = orient(_visible_image(image), job)
            messages.append(label + "：" + message)
            if orientation:
                image = image.rotate(orientation, expand=True, fillcolor=fill)
        visible = _visible_image(image)
        sample = midline_sample(visible) if job.flag("midline") else visible
        skew = estimate(sample, job.number("max-angle", 10), job.checkpoint,
                        job.opt("deskew-method", "hough"), trim_sample=not job.flag("midline"))
        if abs(skew) <= SMALL_ANGLE:
            skew = 0
        messages.append(label + "：校正角度 {:.1f}°".format(skew + orientation))
        target = midline_size(*image.size, skew, job.checkpoint) if job.flag("crop-pages") and skew else None
        if job.flag("crop-pages") and skew:
            messages.append(label + "：" + ("图片裁剪目标 {}×{}".format(*target) if target else
                                           "图片裁剪尺寸无解，保留普通旋转"))
        if skew:
            image = (rotate_crop_scan(image, skew, job.checkpoint, fill=background) if target else
                     rotate_scan(image, skew, interpolation, job.checkpoint, fill=background))
        if target:
            image = image.crop(centered_box(image.size, target))
        if color != "original":
            alpha = image.getchannel("A") if image.mode in ("RGBA", "LA") else None
            image = image.convert("L")
            if color == "mono":
                threshold = otsu(image)
                image = image.point(lambda p: 255 if p > threshold else 0, mode="1")
            if alpha is not None:
                image = image.convert("RGB")
                image.putalpha(alpha)
        if job.flag("trim"):
            image = image.crop(content_box(_visible_image(image), max(0, int(job.number("margin", 12)))))
        if skew or orientation or color != "original" or job.flag("trim"):
            changed.append((aliases[identity], image))
    if changed:
        # add_page shares cloned resources between pages. Duplicate only this
        # resource tree inside the writer, so later pages still resolve to the
        # source tree and nested Form/image aliases cannot affect another page.
        page[NameObject("/Resources")] = page["/Resources"].clone(writer, force_duplicate=True)
        replaced = set()
        for keys, image in changed:
            for key in keys:
                record = page.images[key]
                reference = record.indirect_reference
                identity = reference.idnum, reference.generation
                if identity not in replaced:
                    replace_scan_image(record, image, job)
                    replaced.add(identity)
    if not seen:
        messages.append("第 {} 页：没有可独立处理的扫描图片，保留原页".format(page_number))
    return messages
