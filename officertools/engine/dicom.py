"""DICOM native frame rendering; PNG does not require NumPy."""
import math

import pydicom
from PIL import Image
from pydicom.errors import InvalidDicomError
from pydicom.uid import ExplicitVRBigEndian, ExplicitVRLittleEndian, ImplicitVRLittleEndian
from .common import Result, safe_stem
from .dicom_display import color_image, grayscale, palette
from .dicom_pixels import native_frames, parameters, pixel_key, stored_values


def convert(job):
    try:
        ds = pydicom.dcmread(str(job.file()))
    except InvalidDicomError:
        # A raw DICOM dataset can legitimately omit the Part 10 file header.
        # Validate its pixel module before accepting the detected encoding.
        ds = pydicom.dcmread(str(job.file()), force=True)
    warnings = []
    if job.flag("acr-nema"):
        from .dicom_legacy import prepare
        warnings.extend(prepare(ds))
    rows, cols, bits, samples, count = parameters(ds)
    scale = job.number("scale", 100)
    if not math.isfinite(scale) or scale <= 0:
        raise ValueError("DICOM 缩放比例必须是大于 0 的有限百分数。")
    dimensions = (cols * (scale / 100), rows * (scale / 100))
    if any(not math.isfinite(value) or value > 65535 for value in dimensions):
        raise ValueError("DICOM 缩放后的边长超过 65,535 像素，请降低缩放比例。")
    size = tuple(max(1, int(value + .5)) for value in dimensions)
    profile = job.opt("display-profile", "standard")
    if profile not in ("standard", "original-gray", "original-color"):
        raise ValueError("DICOM 显示兼容方式无效。")
    output_format = job.opt("fmt", "png")
    if output_format not in ("png", "jpeg"):
        raise ValueError("DICOM 输出格式请选择 png 或 jpeg。")
    quality = 80
    if output_format == "jpeg":
        try:
            value = job.number("jpeg-quality", 80)
        except ValueError as error:
            raise ValueError("JPEG 质量须为 5～95 的整数。") from error
        if not math.isfinite(value) or not value.is_integer() or not 5 <= value <= 95:
            raise ValueError("JPEG 质量须为 5～95 的整数。")
        quality = int(value)
    method = job.opt("scale-filter", "lanczos")
    filters = {"nearest": Image.Resampling.NEAREST, "bilinear": Image.Resampling.BILINEAR,
               "bicubic": Image.Resampling.BICUBIC, "lanczos": Image.Resampling.LANCZOS}
    if method not in filters:
        raise ValueError("DICOM 缩放插值方式无效。")
    if "TransferSyntaxUID" not in ds.file_meta:
        if ds[pixel_key(ds)].is_undefined_length:
            raise ValueError("DICOM 缺少压缩传输语法，无法确定解码方式。")
        ds.file_meta.TransferSyntaxUID = (ImplicitVRLittleEndian if ds.is_implicit_VR else
                                          ExplicitVRLittleEndian if ds.is_little_endian else ExplicitVRBigEndian)
    compressed = ds.file_meta.TransferSyntaxUID.is_compressed
    if job.flag("stored-png16"):
        from .dicom_stored import export
        return export(ds, job)
    from .dicom_supplemental import ENHANCED_KEYS
    enhanced = None
    if any(key in ds for key in ENHANCED_KEYS) and profile == "standard":
        from .dicom_enhanced import Plan
        enhanced = Plan(ds, count, job)
    if profile == "original-gray":
        from . import dicom_original
        original_intercept = dicom_original.validate(ds, job)
        if any(key in ds for key in ENHANCED_KEYS):
            dicom_original.unsupported("增强调色板的原版处理尚未核实")
        if not isinstance(original_intercept, int) and scale != 100:
            dicom_original.unsupported("全 16 位无符号路径的缩放尚未核实，请使用 100%")
        size = dicom_original.dimensions(cols, rows, scale)
    elif profile == "original-color":
        from . import dicom_original_color
        original_palette = dicom_original_color.validate(ds, job, (cols, rows), scale, output_format)
    if size[0] * size[1] > 100_000_000:
        raise ValueError("DICOM 缩放后的图片超过一亿像素，请降低缩放比例。")
    if output_format == "jpeg" and max(size) > 65500:
        raise ValueError("JPEG 边长不能超过 65,500 像素，请降低缩放比例或改选 PNG。")
    word_order = job.opt("big-endian-32", "ow")
    if word_order not in ("ow", "integer"):
        raise ValueError("DICOM 32 位大端像素排列请选择 ow（标准字序）或 integer（整型兼容）。")
    if pixel_key(ds) != "PixelData" and (compressed or ds[pixel_key(ds)].is_undefined_length):
        raise ValueError("DICOM 浮点像素不支持封装压缩传输语法。")
    if compressed:
        from .dicom_decode import decoded_frames
        frames = decoded_frames(ds, job)
    else:
        frames = native_frames(ds, word_order)
        if bits == 32 and not ds.is_little_endian and pixel_key(ds) == "PixelData" and word_order == "integer":
            warnings.append("32 位大端整数像素使用明确选择的整型兼容排列；未采用标准 OW 的低位字在前规则。")
        if bits == 32 and pixel_key(ds) == "PixelData" and ds["PixelData"].VR == "OB":
            warnings.append("原生 32 位整数像素使用非标准 OB 编码，按整型容器排列读取；标准文件应使用 OW。")
    overlays, color = [], None
    if job.flag("show-overlays"):
        from .dicom_overlay import origin_override, overlay_color, planes
        origin = origin_override(job.opt("overlay-origin", ""))
        overlays = planes(ds, origin, word_order)
        color = overlay_color(job.opt("overlay-color", "#FFFF00"))
        if origin is not None:
            warnings.append("全部覆盖层使用手动指定原点：行 {}，列 {}；未采用文件原点。".format(*origin))
        outside = [plane["group"] for plane in overlays
                   if plane["x"] >= cols or plane["y"] >= rows
                   or plane["x"] + plane["columns"] <= 0 or plane["y"] + plane["rows"] <= 0]
        if outside:
            warnings.append("覆盖层 {} 按所用原点位于影像外，没有可显示的交集；请核对文件原点。".format("、".join(outside)))
        if enhanced and overlays:
            raise ValueError("DICOM 增强调色板的数据帧覆盖层尚未核实合成语义，请关闭覆盖层后导出。")
    outputs, supplemental_frames = [], 0
    color_transform = None
    if profile == "standard" and not enhanced and ds.get("ICCProfile") and (
            samples == 3 or ds.PhotometricInterpretation == "PALETTE COLOR"):
        from PIL import ImageCms
        from .color_profiles import srgb_transform
        try:
            color_transform = srgb_transform(ds.ICCProfile, "RGB")
        except (TypeError, ValueError, OSError, ImageCms.PyCMSError) as error:
            raise ValueError("DICOM 彩色影像的 ICC 色彩配置无效或与 RGB 像素不符。") from error
    rendered = ((image, None) for image, _ in enhanced.images(frames, job)) if enhanced else (
        (None, packet) for packet in frames)
    output_count = len(enhanced.groups) if enhanced else count
    for n, (image, packet) in enumerate(rendered):
        job.checkpoint(n*100/output_count,"第 {} / {} 张影像".format(n+1,output_count))
        if profile == "original-color":
            image = dicom_original_color.render(*packet, (cols, rows), original_palette, job)
        elif packet is not None:
            data, planar, photometric = packet
            from .dicom_supplemental import pixel_presentation, render as supplemental
            presentation = pixel_presentation(ds, n) if profile == "standard" else ""
            values = stored_values(ds, data, compressed)
            if len(values) != rows * cols * samples:
                raise ValueError("DICOM 解码后的像素数量与行列、通道数不符。")
            if profile == "original-gray":
                image = dicom_original.grayscale(ds, data, (cols, rows), job, original_intercept)
            elif presentation == "COLOR":
                image = supplemental(ds, values, photometric, (cols, rows), job, n, warnings)
                supplemental_frames += 1
            elif samples==3:
                image = color_image(ds, values, planar, photometric, (cols, rows))
            elif photometric == "PALETTE COLOR":
                image = palette(ds, values, (cols, rows))
            else:
                image = grayscale(ds, values, photometric, (cols, rows), job, n, warnings)
        if color_transform is not None and image.mode == "RGB":
            image = ImageCms.applyTransform(image, color_transform)
        if overlays:
            from .dicom_overlay import apply
            image = apply(image, overlays, n, color)
        if image.size != size:
            image = (dicom_original.resize(image, size, job) if profile == "original-gray"
                     else image.resize(size, filters[method]))
        extension = "jpg" if output_format == "jpeg" else "png"
        dest = job.outdir / (safe_stem(job.file()) + "_{:03d}.".format(n + 1) + extension)
        if output_format == "jpeg" and profile == "original-gray":
            try:
                from .dicom_original_jpeg import encode
            except ImportError as error:
                raise ValueError("原版 JPEG 输出需要 NumPy，请使用包含此组件的完整包。") from error
            dest.write_bytes(encode(image, job, quality))
        elif output_format == "jpeg":
            image.save(dest, format="JPEG", quality=quality, subsampling=2,
                       **({"icc_profile": image.info["icc_profile"]} if "icc_profile" in image.info else {}))
        else:
            image.save(dest)
        outputs.append(dest)
    if len(outputs) != output_count:
        raise ValueError("DICOM 帧数据不完整：应导出 {} 张，实际 {} 张。".format(output_count, len(outputs)))
    label = "JPEG（质量 {}）".format(quality) if output_format == "jpeg" else "PNG"
    message = "已导出 {} 帧 8 位 {}，按所选预设应用模态/显示查找表、窗宽窗位或调色板（如适用）。".format(count, label)
    if enhanced:
        message = ("已将 {} 个数据帧按空间、时间维度配对，导出 {} 张 8 位 {}。".format(count, output_count, label)
                   + ("主路径使用显示查找表输出灰度。" if enhanced.gray else
                      "增强调色板使用主/次路径、最高位拼接、混合权重与 ICC 到 sRGB 色彩转换。"))
    if profile == "original-gray":
        if isinstance(original_intercept, int):
            message = ("已导出 {} 帧 8 位 {}，使用原版灰度兼容的整数窗口与 10 位定点截断；"
                       "范围统计包含填充值，缩放采用原版 15 位定点取样及边界规则。").format(count, label)
        else:
            message = ("已导出 {} 帧 8 位 {}，使用原版全 16 位无符号灰度的双次中点取整、"
                       "单精度增益和向零截断；按存储顺序导出，使用顶层窗口，"
                       "不应用 MONOCHROME1/Presentation 反转、查找表、填充值排除或覆盖层。"
                       "逐帧窗口不参与此兼容显示；完整增强 IOD 尚未核实。").format(count, label)
        if output_format == "jpeg":
            message += " JPEG 使用已核实的原版灰度编码与量化取整。"
    if profile == "original-color":
        message = "已按存储顺序导出 {} 帧 8 位 PNG，使用原版彩色兼容的 {} 显示。".format(
            count, ds.PhotometricInterpretation)
        if original_palette is not None:
            message += "普通调色板取高字节，使用首个文件窗口或首帧索引范围做定点映射。"
    if supplemental_frames:
        message += " {} 帧按补充调色板分流：灰度值应用显示设置，彩色索引直接查表。".format(supplemental_frames)
    if color_transform is not None:
        message += " 彩色像素已按 ICC 转换为 sRGB。"
    if job.flag("show-overlays"):
        separate = sum(plane["storage"] == "separate" for plane in overlays)
        embedded = len(overlays) - separate
        message += " 已读取 {} 个独立覆盖层".format(separate)
        if embedded:
            message += "、{} 个嵌入覆盖层".format(embedded)
        message += "，按原点和帧号叠加可见交集，颜色使用所选设置。"
    if scale != 100:
        message += " 缩放 {:g}%，每帧输出 {}×{} 像素。".format(scale, *size)
    if warnings:
        message += "\n" + "\n".join(warnings)
    return Result(message, outputs)
