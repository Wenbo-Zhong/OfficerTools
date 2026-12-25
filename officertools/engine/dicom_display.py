"""DICOM modality, VOI and palette transforms for 8-bit PNG previews."""
import math
import struct

from PIL import Image, ImageOps
from pydicom.multival import MultiValue


def byte(value):
    return round(max(0, min(255, value)))


def lut_descriptor(item, descriptor):
    desc = item.get(descriptor)
    if desc is None or not hasattr(desc, "__len__") or len(desc) != 3:
        raise ValueError("DICOM 查找表描述符必须包含三个值。")
    count, first, depth = (int(value) for value in desc)
    # A signed descriptor VR is chosen by its second value. The entry
    # count and depth remain unsigned even when that VR is SS (PS3.3).
    if item[descriptor].VR == "SS" and -32768 <= count < 0:
        count += 65536
    count = count or 65536
    if not 1 <= count <= 65536 or not 8 <= depth <= 16:
        raise ValueError("DICOM 查找表长度或位深无效。")
    return count, first, depth


def table(ds, item, descriptor="LUTDescriptor", data_key="LUTData"):
    if descriptor not in item or data_key not in item:
        raise ValueError("DICOM 查找表缺少描述符或数据：" + data_key)
    count, first, depth = lut_descriptor(item, descriptor)
    data = item.get(data_key)
    if data is None:
        raise ValueError("DICOM 查找表数据长度与描述符不符：" + data_key)
    if isinstance(data, bytes):
        if len(data) == count * 2:
            values = list(struct.unpack(("<" if ds.is_little_endian else ">") + str(count) + "H", data))
        elif depth == 8 and len(data) in (count, count + count % 2):
            values = list(data[:count])
        else:
            raise ValueError("DICOM 查找表数据长度与描述符不符：" + data_key)
    else:
        values = [int(value) for value in (data if isinstance(data, (list, tuple, MultiValue)) else [data])]
    if len(values) != count or any(value < 0 or value >= 1 << depth for value in values):
        raise ValueError("DICOM 查找表内容超出声明范围：" + data_key)
    return values, first, depth


def lookup(values, lut, first):
    last = len(lut) - 1
    return [lut[0] if value <= first else lut[last] if value >= first + last
            else lut[int(value - first)] for value in values]


def select(item, key, index):
    value = item.get(key)
    if value is None:
        raise ValueError("DICOM 缺少显示参数：" + key)
    values = value if isinstance(value, (list, tuple, MultiValue)) else [value]
    if not 0 <= index < len(values):
        raise ValueError("DICOM {} 只有 {} 个预设，不能选第 {} 个。".format(key, len(values), index + 1))
    result = float(values[index])
    if not math.isfinite(result):
        raise ValueError("DICOM 显示参数必须是有限数值：" + key)
    return result


def frame_settings(ds, index, sequence):
    """Enhanced multiframe settings override shared and top-level values."""
    for name, pos in (("PerFrameFunctionalGroupsSequence", index),
                      ("SharedFunctionalGroupsSequence", 0)):
        groups = ds.get(name)
        if groups:
            if pos >= len(groups):
                raise ValueError("DICOM 每帧显示参数数量不足。")
            settings = groups[pos].get(sequence)
            if settings:
                return settings[0]
    return ds


def relative(value, center, width):
    difference = value - center
    # Opposite large signs can overflow the subtraction although the ratio
    # is representable. Dividing each operand first is safe in that case.
    return difference / width if math.isfinite(difference) else value / width - center / width


def window_levels(values, width, center, function):
    if not math.isfinite(width) or not math.isfinite(center):
        raise ValueError("DICOM 窗宽窗位必须是有限数值。")
    if function not in ("LINEAR", "LINEAR_EXACT", "SIGMOID"):
        raise ValueError("不支持此 DICOM 窗宽函数：" + function)
    if width < (1 if function == "LINEAR" else 0) or (width == 0):
        raise ValueError("DICOM 窗宽无效：LINEAR 至少为 1，其他函数必须大于 0。")
    if function == "SIGMOID":
        return [1 / (1 + math.exp(max(-700, min(700, -4 * relative(value, center, width)))))
                for value in values]
    if function == "LINEAR":
        if width == 1:
            return [0 if value <= center - .5 else 1 for value in values]
        center -= .5
        width -= 1
    return [max(0, min(1, relative(value, center, width) + .5)) for value in values]


def padding_mask(ds, values):
    prefix = ("Float" if "FloatPixelData" in ds else
              "DoubleFloat" if "DoubleFloatPixelData" in ds else "")
    key, limit_key = prefix + "PixelPaddingValue", prefix + "PixelPaddingRangeLimit"
    if prefix and ((key in ds) != (limit_key in ds)):
        raise ValueError("DICOM 浮点填充值与范围上限必须同时提供。")
    if key not in ds:
        return [False] * len(values)
    padding, limit = float(ds.get(key)), float(ds.get(limit_key, ds.get(key)))
    if math.isnan(padding) or math.isnan(limit):
        # NaN has no ordering. It identifies NaN padding, not finite values.
        return [math.isnan(value) for value in values]
    lower, upper = sorted((padding, limit))
    return [lower <= value <= upper for value in values]


def range_levels(values, lower, upper):
    if lower == upper:
        return [0] * len(values)
    span = upper - lower
    if not math.isfinite(span):
        return [0 if value <= lower else 1 if value >= upper else
                (value / 2 - lower / 2) / (upper / 2 - lower / 2) for value in values]
    return [0 if value <= lower else 1 if value >= upper else
            (value - lower) / span for value in values]


def presentation(ds, levels, photo, size):
    if "PresentationLUTSequence" in ds:
        sequence = ds.PresentationLUTSequence
        if len(sequence) != 1:
            raise ValueError("DICOM 显示查找表序列必须包含且仅包含一个表。")
        lut, first, depth = table(ds, sequence[0])
        if first != 0:
            raise ValueError("DICOM 显示查找表的首个输入值必须为 0。")
        # PS3.3 C.11.6: implicitly scale the full output range of the VOI
        # transform to the table's input range, regardless of bit depth.
        # Quantize to the nearest table entry only here, never to 8 bits first.
        last, maximum = len(lut) - 1, (1 << depth) - 1
        pixels = bytes(byte(lut[round(level * last)] * 255 / maximum) for level in levels)
        return Image.frombytes("L", size, pixels)
    image = Image.frombytes("L", size, bytes(byte(level * 255) for level in levels))
    shape = str(ds.get("PresentationLUTShape", "INVERSE" if photo == "MONOCHROME1" else "IDENTITY"))
    if shape not in ("IDENTITY", "INVERSE"):
        raise ValueError("不支持此 DICOM 显示查找表形状：" + shape)
    return ImageOps.invert(image) if shape == "INVERSE" else image


def grayscale(ds, values, photo, size, job, frame, warnings=None):
    invalid = [not math.isfinite(value) for value in values]
    padded = padding_mask(ds, values)
    values = [0 if bad else value for value, bad in zip(values, invalid)]
    modality = frame_settings(ds, frame, "PixelValueTransformationSequence")
    if modality.get("ModalityLUTSequence"):
        lut, first, _ = table(ds, modality.ModalityLUTSequence[0])
        values = lookup(values, lut, first)
    elif "RescaleSlope" in modality or "RescaleIntercept" in modality:
        slope, intercept = select(modality, "RescaleSlope", 0), select(modality, "RescaleIntercept", 0)
        if slope == 0:
            raise ValueError("DICOM RescaleSlope 不能为 0。")
        values = [value * slope + intercept for value in values]
    invalid = [bad or not math.isfinite(value) for bad, value in zip(invalid, values)]
    values = [0 if bad else value for value, bad in zip(values, invalid)]
    voi = frame_settings(ds, frame, "FrameVOILUTSequence")
    mode = job.opt("voi-mode", "auto")
    if mode not in ("auto", "window", "lut", "range"):
        raise ValueError("DICOM 显示方式无效。")
    preset = job.number("voi-preset", 1)
    if preset < 1 or not float(preset).is_integer():
        raise ValueError("DICOM 显示预设序号必须为正整数。")
    index = int(preset) - 1
    width = job.number("window-width", 0)
    if width < 0 or not math.isfinite(width):
        raise ValueError("手动窗宽必须大于 0，或填 0 使用文件设置。")
    if width:
        levels = window_levels(values, width, job.number("window-center", 0), "LINEAR")
    elif mode == "lut" or (mode == "auto" and voi.get("VOILUTSequence")):
        sequence = voi.get("VOILUTSequence") or []
        if not 0 <= index < len(sequence):
            raise ValueError("DICOM 没有第 {} 个 VOI 查找表预设。".format(index + 1))
        lut, first, depth = table(ds, sequence[index])
        levels = [value / ((1 << depth) - 1) for value in lookup(values, lut, first)]
    elif mode == "window" or (mode == "auto" and ("WindowWidth" in voi or "WindowCenter" in voi)):
        levels = window_levels(values, select(voi, "WindowWidth", index), select(voi, "WindowCenter", index),
                               str(voi.get("VOILUTFunction", "LINEAR")).upper())
    else:
        usable = [value for value, bad, pad in zip(values, invalid, padded) if not bad and not pad]
        lower, upper = ((0, 1) if int(ds.BitsAllocated) == 1 else
                        (min(usable), max(usable)) if usable else (0, 0))
        levels = range_levels(values, lower, upper)
    image = presentation(ds, levels, photo, size)
    if any(invalid):
        image.putdata([0 if bad else value for value, bad in zip(image.getdata(), invalid)])
        if warnings is not None:
            warnings.append("第 {} 帧：{} 个非有限像素（NaN/无穷或变换溢出）以黑色显示，"
                            "未用于有效像素范围计算。".format(frame + 1, sum(invalid)))
    return image


def palette(ds, values, size):
    if ds.get("PixelPresentation") in ("MIXED", "COLOR"):
        raise ValueError("DICOM 补充调色板需要先按原始像素分流，不能作为普通调色板使用。")
    channels, descriptions = [], []
    for color in ("Red", "Green", "Blue"):
        descriptor = color + "PaletteColorLookupTableDescriptor"
        data_key = color + "PaletteColorLookupTableData"
        segmented = "Segmented" + data_key
        if data_key in ds:
            lut, first, depth = table(ds, ds, descriptor, data_key)
        elif segmented in ds and descriptor in ds:
            from .dicom_palette import expand_segments
            count, first, depth = lut_descriptor(ds, descriptor)
            lut = expand_segments(ds.get(segmented), depth, ds.is_little_endian, count)
        else:
            raise ValueError("DICOM 缺少调色板数据：" + color)
        descriptions.append((len(lut), first, depth))
        channels.append(bytes(byte(value * 255 / ((1 << depth) - 1)) for value in lookup(values, lut, first)))
    if len(set(descriptions)) != 1:
        raise ValueError("DICOM 普通调色板的 RGB 长度、首个映射值和位深必须一致。")
    return Image.merge("RGB", [Image.frombytes("L", size, channel) for channel in channels])


def color_image(ds, values, planar, photo, size):
    maximum = (1 << int(ds.BitsStored)) - 1
    if photo == "YBR_FULL":
        length = size[0] * size[1]
        triples = zip(values[:length], values[length:2 * length], values[2 * length:]) if planar == 1 else zip(
            values[::3], values[1::3], values[2::3])
        midpoint = 1 << (int(ds.BitsStored) - 1)
        scale, pixels = 255 / maximum, bytearray()
        for y, cb, cr in triples:
            cb, cr = cb - midpoint, cr - midpoint
            # PS3.3 C.7.6.3.1.2 / ISO 10918-5: apply the matrix to the
            # original channel precision, then round to the nearest byte.
            rgb = (y + 1.402 * cr,
                   y - .114 * 1.772 / .587 * cb - .299 * 1.402 / .587 * cr,
                   y + 1.772 * cb)
            pixels.extend(max(0, min(255, int(value * scale + .5))) for value in rgb)
        return Image.frombytes("RGB", size, bytes(pixels))
    data = bytes(byte(value * 255 / maximum) for value in values)
    if photo != "RGB":
        raise ValueError("解码后仍存在不支持的 DICOM 彩色排列：" + photo)
    if planar == 1:
        length = size[0] * size[1]
        return Image.merge("RGB", [Image.frombytes("L", size, data[n * length:(n + 1) * length])
                                   for n in range(3)])
    return Image.frombytes("RGB", size, data)
