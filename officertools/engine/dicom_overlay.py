"""Decode separate and retired native embedded DICOM overlay planes."""
import re

from PIL import Image, ImageColor


def origin_override(text):
    if not text.strip():
        return None
    if not re.fullmatch(r"\s*[+-]?\d+\s*[,，\\]\s*[+-]?\d+\s*", text):
        raise ValueError("DICOM 覆盖层原点请填写两个整数：行,列；留空使用文件原点。")
    origin = tuple(int(part.strip()) for part in re.split(r"[,，\\]", text))
    if any(not -32768 <= value <= 32767 for value in origin):
        raise ValueError("DICOM 覆盖层原点必须在有符号 16 位整数范围内。")
    return origin


def embedded_data(ds, label, rows, columns, count, start, allocated, position, big_endian_32):
    from .dicom_pixels import parameters, pixel_key

    if pixel_key(ds) != "PixelData":
        raise ValueError("DICOM 嵌入像素位覆盖层 {} 需要整数像素，不支持浮点像素。".format(label))
    image_rows, image_columns, bits, samples, image_frames = parameters(ds)
    if samples != 1:
        raise ValueError("DICOM 嵌入像素位覆盖层 {} 需要单通道像素。".format(label))
    syntax = getattr(ds.file_meta, "TransferSyntaxUID", None)
    if (syntax is not None and syntax.is_compressed) or ds["PixelData"].is_undefined_length:
        raise ValueError("DICOM 嵌入像素位覆盖层 {} 需要原生未压缩像素；压缩解码不能保留闲置位。".format(label))
    if allocated != bits or not 0 <= position < bits:
        raise ValueError("DICOM 嵌入像素位覆盖层 {} 的位深或位位置与影像不符。".format(label))
    low, high = int(ds.HighBit) + 1 - int(ds.BitsStored), int(ds.HighBit)
    if low <= position <= high:
        raise ValueError("DICOM 嵌入像素位覆盖层 {} 的位位置占用了有效像素位。".format(label))
    if (rows, columns) != (image_rows, image_columns):
        raise ValueError("DICOM 嵌入像素位覆盖层 {} 当前仅支持与影像行列数一致的位面；不同尺寸的存储排列尚未核实。".format(label))
    if start != 0 or count != image_frames:
        raise ValueError("DICOM 嵌入像素位覆盖层 {} 必须从第 1 帧开始，覆盖帧数等于影像帧数。".format(label))
    raw = ds.PixelData
    if not isinstance(raw, bytes) or len(raw) < rows * columns * count * (bits // 8):
        raise ValueError("DICOM 嵌入像素位覆盖层 {} 的原始像素数据不完整。".format(label))
    if ds["PixelData"].VR != "OW" and not (bits == 8 and ds["PixelData"].VR == "OB"):
        raise ValueError("DICOM 嵌入像素位覆盖层 {} 的原始像素数据需要 OW，8 位也可用 OB。".format(label))
    if bits == 8 and not ds.is_little_endian and ds["PixelData"].VR == "OW":
        if len(raw) % 2:
            raise ValueError("DICOM 大端嵌入覆盖层 {} 缺少完整像素字。".format(label))
        swapped = bytearray(len(raw))
        swapped[::2], swapped[1::2] = raw[1::2], raw[::2]
        raw = bytes(swapped)
    # OW's low word precedes its high word even for 32-bit pixel cells.
    # Big-endian swaps bytes within each word, not the word sequence.
    byte = (position // 8 if ds.is_little_endian or bits == 8
            else (position // 16) * 2 + 1 - (position % 16) // 8)
    if bits == 32 and not ds.is_little_endian and big_endian_32 == "integer":
        byte = 3 - position // 8
    return dict(data=raw, stride=bits // 8, byte=byte, mask=1 << (position % 8))


def planes(ds, origin=None, big_endian_32="ow"):
    result = []
    groups = sorted({tag.group for tag in ds.keys() if 0x6000 <= tag.group <= 0x601E
                     and tag.group % 2 == 0})
    image_frames = int(ds.get("NumberOfFrames", 1))
    for group in groups:
        label = "{:04X}".format(group)

        def value(element, default=None):
            item = ds.get((group, element))
            return default if item is None else item.value

        embedded = (group, 0x3000) not in ds
        required = (0x0010, 0x0011, 0x0040, 0x0050, 0x0100, 0x0102)
        if any((group, element) not in ds for element in required):
            raise ValueError("DICOM 覆盖层 {} 缺少尺寸、原点、类型或位深参数。".format(label))
        rows, columns = int(value(0x0010)), int(value(0x0011))
        if rows <= 0 or columns <= 0 or value(0x0040) not in ("G", "R"):
            raise ValueError("DICOM 覆盖层 {} 的尺寸或类型无效。".format(label))
        allocated, position = int(value(0x0100)), int(value(0x0102))
        if not embedded and (allocated != 1 or position != 0):
            raise ValueError("DICOM 独立覆盖层 {} 必须为 1 位、位位置为 0。".format(label))
        location = value(0x0050) if origin is None else origin
        if not hasattr(location, "__len__") or len(location) != 2:
            raise ValueError("DICOM 覆盖层 {} 原点必须包含行和列。".format(label))
        y, x = int(location[0]) - 1, int(location[1]) - 1
        multi = (group, 0x0015) in ds
        if (group, 0x0051) in ds and not multi:
            raise ValueError("DICOM 覆盖层 {} 指定了起始帧但缺少覆盖层帧数。".format(label))
        count, start = int(value(0x0015, 1)), int(value(0x0051, 1)) - 1
        if count <= 0 or start < 0 or start + count > image_frames:
            raise ValueError("DICOM 覆盖层 {} 帧范围超出影像。".format(label))
        plane = dict(group=label, rows=rows, columns=columns, x=x, y=y,
                     frames=count, start=start, multi=multi or embedded,
                     storage="embedded" if embedded else "separate")
        if embedded:
            plane.update(embedded_data(ds, label, rows, columns, count, start, allocated, position, big_endian_32))
            result.append(plane)
            continue
        element = ds[(group, 0x3000)]
        raw = element.value
        if not isinstance(raw, bytes) or len(raw) * 8 < rows * columns * count:
            raise ValueError("DICOM 覆盖层 {} 数据不完整。".format(label))
        if element.VR not in ("OB", "OW"):
            raise ValueError("DICOM 覆盖层 {} 数据需要 OB/OW 编码。".format(label))
        if element.VR == "OW" and not ds.is_little_endian:
            if len(raw) % 2:
                raise ValueError("DICOM 大端覆盖层 {} 缺少完整字。".format(label))
            swapped = bytearray(len(raw))
            swapped[::2], swapped[1::2] = raw[1::2], raw[::2]
            raw = bytes(swapped)
        plane["data"] = raw
        result.append(plane)
    return result


def overlay_color(text):
    try:
        color = ImageColor.getrgb(text)
    except (ValueError, TypeError) as exc:
        raise ValueError("DICOM 覆盖层颜色无效，请填写 #RRGGBB 或颜色名称。") from exc
    if len(color) != 3:
        raise ValueError("DICOM 覆盖层颜色需要不含透明通道的 RGB 颜色。")
    return color


def apply(image, overlays, frame, color):
    for plane in overlays:
        index = frame - plane["start"] if plane["multi"] else 0
        if not 0 <= index < plane["frames"]:
            continue
        x, y = plane["x"], plane["y"]
        rows, columns = plane["rows"], plane["columns"]
        left, top = max(0, x), max(0, y)
        right, bottom = min(image.width, x + columns), min(image.height, y + rows)
        if right <= left or bottom <= top:
            continue
        # Only decode the visible intersection. Origins are signed, one-based
        # row/column coordinates; clipping must never wrap a negative index.
        data, offset = plane["data"], index * rows * columns
        mask = bytearray()
        for row in range(top - y, bottom - y):
            start = offset + row * columns + left - x
            if plane["storage"] == "embedded":
                stride, byte, flag = plane["stride"], plane["byte"], plane["mask"]
                mask.extend(255 if data[pixel * stride + byte] & flag else 0
                            for pixel in range(start, start + right - left))
            else:
                mask.extend(255 if data[bit // 8] & (1 << (bit % 8)) else 0
                            for bit in range(start, start + right - left))
        if not any(mask):
            continue
        if image.mode != "RGB":
            image = image.convert("RGB")
        image.paste(color, (left, top, right, bottom),
                    Image.frombytes("L", (right - left, bottom - top), bytes(mask)))
    return image
