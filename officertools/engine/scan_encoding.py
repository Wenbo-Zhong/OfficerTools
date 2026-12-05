"""Selectable scan fill and original-compatible JPEG without a second encoding."""
import tempfile
from pathlib import Path

from PIL import Image, ImageColor
from pypdf.generic import EncodedStreamObject, NameObject, NumberObject

from .common import find_tool, run_cmd


def rotation_fill(job):
    try:
        color = ImageColor.getrgb(job.opt("rotation-fill", "#FFFFFF"))
        if len(color) != 3:
            raise ValueError("Only RGB fill is supported.")
        return color
    except ValueError as error:
        raise ValueError("旋转填充颜色须为颜色名称或 #RRGGBB。") from error


def replace_scan_image(record, image, job):
    encoder = job.opt("scan-jpeg", "standard")
    if encoder not in ("standard", "original"):
        raise ValueError("请选择标准或原版兼容的扫描 JPEG 方式。")
    quality = max(10, min(100, int(job.number("quality", 92))))
    if encoder == "standard" or image.mode not in ("RGB", "L"):
        record.replace(image, quality=quality)
        return
    reference = record.indirect_reference
    if reference is None or not hasattr(reference.pdf, "_id_translated"):
        raise ValueError("扫描 JPEG 只能替换输出文档中的独立图片。")
    executable = find_tool(["cjpeg"])
    if not executable:
        raise RuntimeError("原版兼容扫描 JPEG 需要内置 cjpeg；请安装完整包或 libjpeg-turbo。")
    with tempfile.TemporaryDirectory(prefix="officertools-scan-jpeg-") as folder:
        source, target = Path(folder)/"scan.ppm", Path(folder)/"scan.jpeg"
        image.save(source, "PPM")
        run_cmd([executable, "-quality", str(quality), "-sample", "2x2,1x1,1x1",
                 "-dct", "fast", "-outfile", str(target), str(source)])
        job.checkpoint()
        data = target.read_bytes()
    stream = EncodedStreamObject()
    stream._data = data
    stream.update({
        NameObject("/Type"): NameObject("/XObject"),
        NameObject("/Subtype"): NameObject("/Image"),
        NameObject("/Width"): NumberObject(image.width),
        NameObject("/Height"): NumberObject(image.height),
        NameObject("/BitsPerComponent"): NumberObject(8),
        NameObject("/ColorSpace"): NameObject("/DeviceRGB" if image.mode == "RGB" else "/DeviceGray"),
        NameObject("/Filter"): NameObject("/DCTDecode"),
    })
    stream.indirect_reference = reference
    reference.pdf._objects[reference.idnum-1] = stream
    # Do not ask pypdf to extract the JPEG: its helper can recompress it.
    record.name = record.name.rsplit(".", 1)[0]+".jpeg"
    record.data = data
    record.image = image.copy()
