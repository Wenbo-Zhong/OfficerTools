"""Supplemental color for MONOCHROME2, per PS3.3 C.8.16.2.1.1.1."""
from PIL import Image

from .dicom_display import byte, grayscale, lookup, table


FRAME_TYPES = ("MRImageFrameTypeSequence", "CTImageFrameTypeSequence")
ENHANCED_KEYS = ("DataFrameAssignmentSequence", "EnhancedPaletteColorLookupTableSequence",
                 "BlendingLUT1Sequence", "BlendingLUT2Sequence")


def pixel_presentation(ds, frame):
    """Resolve a frame's presentation; MIXED is never a usable frame value."""
    if any(key in ds for key in ENHANCED_KEYS):
        raise ValueError("DICOM 增强调色板的多数据帧混合流程尚未支持，不能按普通灰度代替。")
    for name, index in (("PerFrameFunctionalGroupsSequence", frame),
                        ("SharedFunctionalGroupsSequence", 0)):
        groups = ds.get(name)
        if not groups:
            continue
        if index >= len(groups):
            raise ValueError("DICOM 逐帧显示参数数量不足。")
        found = []
        for key in FRAME_TYPES:
            sequence = groups[index].get(key)
            if sequence is None:
                continue
            if len(sequence) != 1 or "PixelPresentation" not in sequence[0]:
                raise ValueError("DICOM 逐帧 PixelPresentation 缺失或帧类型序列不唯一。")
            found.append(str(sequence[0].PixelPresentation))
        if len(found) > 1:
            raise ValueError("DICOM 同一帧包含多种影像帧类型，无法确定 PixelPresentation。")
        if found:
            result = found[0]
            break
    else:
        result = str(ds.get("PixelPresentation", ""))
    if result == "MIXED":
        raise ValueError("DICOM PixelPresentation=MIXED 需要明确的 MR/CT 逐帧 COLOR 或 MONOCHROME 设置。")
    if result not in ("", "COLOR", "MONOCHROME", "TRUE_COLOR"):
        raise ValueError("不支持此 DICOM PixelPresentation：" + result)
    declared = str(ds.get("PixelPresentation", ""))
    if declared not in ("", "MIXED", result):
        raise ValueError("DICOM 逐帧 PixelPresentation 与全局声明不一致。")
    if result == "TRUE_COLOR" and str(ds.PhotometricInterpretation).startswith("MONOCHROME"):
        raise ValueError("DICOM TRUE_COLOR 不能使用 MONOCHROME 灰度解释。")
    return result


def color_tables(ds):
    channels, descriptors = [], []
    for color in ("Red", "Green", "Blue"):
        descriptor = color+"PaletteColorLookupTableDescriptor"
        desc = ds.get(descriptor)
        if desc is None or not hasattr(desc, "__len__") or len(desc) != 3:
            raise ValueError("DICOM 补充调色板缺少有效描述符：" + color)
        desc = tuple(int(value) for value in desc)
        # The image Supplemental Palette module uses 16-bit RGB entries.
        # Validate before decoding data so unsupported depth is unambiguous.
        if desc[2] != 16:
            raise ValueError("DICOM 补充调色板 RGB 表项必须为 16 位。")
        lut, first, depth = table(ds, ds, descriptor, color+"PaletteColorLookupTableData")
        descriptors.append((len(lut), first, depth))
        channels.append(lut)
    if len(set(descriptors)) != 1:
        raise ValueError("DICOM 补充调色板的 RGB 长度、首个映射值和位深必须一致。")
    return channels, descriptors[0][1]


def render(ds, values, photo, size, job, frame, warnings):
    if photo != "MONOCHROME2" or "PixelData" not in ds or int(ds.SamplesPerPixel) != 1:
        raise ValueError("DICOM 补充调色板当前需要单通道整数 MONOCHROME2 像素。")
    lossless_pixels(ds, "补充调色板")
    channels, first = color_tables(ds)
    gray_values = [value for value in values if value < first]
    color_values = [value for value in values if value >= first]
    # Keep color indices out of every grayscale operation, including the
    # observed range used when no VOI transform is provided.
    gray = (iter(grayscale(ds, gray_values, photo, (len(gray_values), 1), job, frame, warnings).getdata())
            if gray_values else iter(()))
    rgb_channels = [lookup(color_values, lut, first) for lut in channels]
    colors = iter(zip(*rgb_channels))
    pixels = bytearray()
    for value in values:
        if value < first:
            level = next(gray)
            pixels.extend((level, level, level))
        else:
            pixels.extend(byte(component*255/65535) for component in next(colors))
    return Image.frombytes("RGB", size, bytes(pixels))


def lossless_pixels(ds, label):
    """Palette indices require lossless samples in both color pipelines."""
    if str(ds.get("LossyImageCompression", "00")) != "00":
        raise ValueError("DICOM {}不能用于已声明有损压缩的像素，颜色索引可能已改变。".format(label))
    syntax = ds.file_meta.TransferSyntaxUID
    # A lossy transfer syntax cannot be made safe by an absent or incorrect
    # LossyImageCompression flag. Only known lossless image syntaxes qualify.
    lossless = {"1.2.840.10008.1.2.5", "1.2.840.10008.1.2.4.57",
                "1.2.840.10008.1.2.4.70", "1.2.840.10008.1.2.4.80",
                "1.2.840.10008.1.2.4.90", "1.2.840.10008.1.2.4.201",
                "1.2.840.10008.1.2.4.202"}
    if syntax.is_compressed and str(syntax) not in lossless:
        raise ValueError("DICOM {}需要已核实的无损压缩传输语法，不能使用有损或未知编码。".format(label))
