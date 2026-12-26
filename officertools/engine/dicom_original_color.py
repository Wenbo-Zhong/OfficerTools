"""Opt-in DCM2JPG 11/02 native 8-bit colour rendering (D4 and follow-up BMPs)."""
import math

from PIL import Image
from pydicom.uid import ExplicitVRLittleEndian

from .dicom_display import select, table
from .dicom_supplemental import ENHANCED_KEYS


def _unsupported(reason):
    raise ValueError("原版彩色兼容仅支持" + reason + "。其他影像请改选 standard 标准显示。")


def _palette(ds, size):
    # DCM2JPG builds its display table once, using the first frame's indices
    # even if later frames cover a wider range. No rescale / VOI LUT here.
    data = ds.PixelData
    n = size[0] * size[1]
    if not isinstance(data, bytes) or len(data) < n:
        raise ValueError("DICOM 调色板索引数据不完整。")
    if "WindowWidth" in ds or "WindowCenter" in ds:
        width = select(ds, "WindowWidth", 0)
        center = select(ds, "WindowCenter", 0)
        if not (width.is_integer() and center.is_integer() and 1 <= width <= 255 and 0 <= center <= 255):
            _unsupported("1～255 的整数窗宽和 0～255 的整数窗位")
    else:
        first = data[:n]
        low, high = min(first), max(first)
        width, center = high - low, (low + high) // 2
    # 47FDFE–47FEE6: signed 16.16 gain, truncate towards zero before
    # adding 128. Keep the first entry zero *before* this transform.
    gain = round(2**24 / width) if width else 0

    def channel(value):
        if not gain:
            return value
        offset = (value - center) * gain
        if not -2**31 <= offset < 2**31:
            _unsupported("未溢出的 16 位定点映射")
        return max(0, min(255, 128 + math.trunc(offset / 65536)))

    channels = []
    for name in ("Red", "Green", "Blue"):
        base = name + "PaletteColorLookupTable"
        if "Segmented" + base + "Data" in ds:
            _unsupported("非分段调色板")
        values, start, depth = table(ds, ds, base + "Descriptor", base + "Data")
        if start != 0 or depth != 16 or len(values) > 256:
            _unsupported("从 0 起、最多 256 项的 16 位普通调色板")
        channels.append(bytes(channel(v >> 8 if i else 0) for i, v in enumerate(values)))
    if len({len(c) for c in channels}) != 1:
        _unsupported("三个通道长度一致的调色板")
    length = n * int(ds.get("NumberOfFrames", 1))
    if max(memoryview(data)[:length]) >= len(channels[0]):
        _unsupported("索引均在表内的普通调色板")
    return bytes(component for rgb in zip(*channels) for component in rgb)


def validate(ds, job, size, scale, output_format):
    if (ds.file_meta.TransferSyntaxUID != ExplicitVRLittleEndian
            or (ds.BitsAllocated, ds.BitsStored, ds.HighBit, ds.PixelRepresentation) != (8, 8, 7, 0)
            or ds.PhotometricInterpretation not in ("RGB", "YBR_FULL", "PALETTE COLOR")):
        _unsupported("未压缩显式小端、无符号 8 位 RGB、YBR_FULL 和普通调色板")
    if output_format != "png" or scale != 100 or job.flag("show-overlays"):
        _unsupported("100% 原尺寸 PNG，需关闭覆盖层")
    if (job.opt("voi-mode", "auto") != "auto" or job.number("window-width", 0) != 0
            or job.number("voi-preset", 1) != 1):
        _unsupported("auto 模式及首个文件预设，手动窗宽请填 0")
    if any(key in ds for key in ENHANCED_KEYS + (
            "PerFrameFunctionalGroupsSequence", "SharedFunctionalGroupsSequence", "ICCProfile",
            "ModalityLUTSequence", "VOILUTSequence", "PresentationLUTSequence",
            "RescaleSlope", "RescaleIntercept", "AlphaPaletteColorLookupTableData")):
        _unsupported("不带增强、ICC、透明通道或额外显示变换的数据")
    if ds.PhotometricInterpretation == "PALETTE COLOR":
        return _palette(ds, size)
    return None


def render(data, planar, photo, size, palette, job):
    if palette is not None:
        image = Image.frombytes("P", size, data)
        image.putpalette(palette)
        return image.convert("RGB")
    if not planar and photo == "RGB":
        return Image.frombytes("RGB", size, data)
    if planar:
        length = size[0] * size[1]
        channels = [data[i * length:(i + 1) * length] for i in range(3)]
        if photo == "RGB":
            return Image.merge("RGB", [Image.frombytes("L", size, c) for c in channels])
    else:
        channels = (data[::3], data[1::3], data[2::3])
    pixels = bytearray()
    for i, (y, cb, cr) in enumerate(zip(*channels)):
        if i % 65536 == 0:
            job.checkpoint()
        cb -= 128
        cr -= 128
        # 480C60–480CBE: green rounds the chroma correction before
        # adding Y. Integer coefficients avoid moving exact half ties.
        red = y + round(14022 * cr / 10000)
        green = y + round((-3456 * cb - 7145 * cr) / 10000)
        blue = y + round(1771 * cb / 1000)
        pixels.extend((max(0, min(255, red)), max(0, min(255, green)), max(0, min(255, blue))))
    return Image.frombytes("RGB", size, bytes(pixels))
