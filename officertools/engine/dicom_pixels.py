"""Read integer and floating DICOM pixels without a NumPy dependency."""
import struct


def pixel_key(ds):
    keys = [key for key in ("PixelData", "FloatPixelData", "DoubleFloatPixelData",
                            "PixelDataProviderURL") if key in ds]
    if len(keys) > 1:
        raise ValueError("DICOM 同时包含多种像素数据，无法确定使用哪一种。")
    if not keys or keys[0] == "PixelDataProviderURL":
        raise ValueError("DICOM 不包含本地像素数据，不能导出为图片。")
    return keys[0]


def parameters(ds):
    key = pixel_key(ds)
    floating = key != "PixelData"
    required = ("Rows", "Columns", "BitsAllocated", "SamplesPerPixel", "PhotometricInterpretation")
    if not floating:
        required += ("BitsStored", "HighBit", "PixelRepresentation")
    missing = [key for key in required if key not in ds]
    if missing:
        raise ValueError("DICOM 缺少像素参数：" + "、".join(missing))
    try:
        rows, columns = int(ds.Rows), int(ds.Columns)
        bits = int(ds.BitsAllocated)
        samples, count = int(ds.SamplesPerPixel), int(getattr(ds, "NumberOfFrames", 1))
    except (ValueError, TypeError) as exc:
        raise ValueError("DICOM 行列、帧数或位深不是有效整数；请检查文件像素参数。") from exc
    if rows <= 0 or columns <= 0 or count <= 0:
        raise ValueError("DICOM 行列数和帧数必须为正数。")
    photo = str(ds.PhotometricInterpretation)
    if floating:
        expected_bits, vr = (32, "OF") if key == "FloatPixelData" else (64, "OD")
        if bits != expected_bits or ds[key].VR != vr:
            raise ValueError("DICOM {} 需要 {} 位 {} 像素。".format(key, expected_bits, vr))
        if samples != 1 or photo != "MONOCHROME2":
            raise ValueError("DICOM 浮点像素需要单通道 MONOCHROME2。")
        if any(field in ds for field in ("BitsStored", "HighBit", "PixelRepresentation")):
            raise ValueError("DICOM 浮点像素不应包含 BitsStored、HighBit 或 PixelRepresentation。")
        return rows, columns, bits, samples, count
    stored, high = int(ds.BitsStored), int(ds.HighBit)
    if bits not in (1, 8, 16, 32) or not 1 <= stored <= bits or not stored - 1 <= high < bits:
        raise ValueError("DICOM 位深参数无效；支持 1/8/16/32 位整数像素。")
    if int(ds.PixelRepresentation) not in (0, 1):
        raise ValueError("DICOM 像素符号参数必须为 0 或 1。")
    if samples == 1 and photo not in ("MONOCHROME1", "MONOCHROME2", "PALETTE COLOR"):
        raise ValueError("不支持此单通道 DICOM 颜色解释：" + photo)
    if samples == 3:
        if photo not in ("RGB", "YBR_FULL", "YBR_FULL_422", "YBR_RCT", "YBR_ICT"):
            raise ValueError("不支持此 DICOM 彩色排列：" + photo)
        if photo in ("YBR_RCT", "YBR_ICT"):
            uid = str(getattr(ds.file_meta, "TransferSyntaxUID", ""))
            if uid not in ("1.2.840.10008.1.2.4.90", "1.2.840.10008.1.2.4.91",
                           "1.2.840.10008.1.2.4.201", "1.2.840.10008.1.2.4.202",
                           "1.2.840.10008.1.2.4.203"):
                raise ValueError("DICOM YBR_RCT/YBR_ICT 需要 JPEG 2000 压缩传输语法。")
        if int(ds.PixelRepresentation) or bits == 1:
            raise ValueError("彩色 DICOM 需要无符号 8/16/32 位通道。")
        if int(getattr(ds, "PlanarConfiguration", -1)) not in (0, 1):
            raise ValueError("DICOM 缺少有效的彩色通道排列参数。")
    elif samples != 1:
        raise ValueError("DICOM 仅支持单通道灰度、调色板或三通道彩色。")
    return rows, columns, bits, samples, count


def native_frames(ds, big_endian_32="ow"):
    rows, columns, bits, samples, count = parameters(ds)
    raw = ds.get(pixel_key(ds))
    if not isinstance(raw, bytes):
        raise ValueError("DICOM 像素数据为空或不是有效字节流。")
    # OW encodes words even when the samples are bytes. Swap the whole
    # element before slicing frames: an odd frame can straddle a word.
    if bits in (1, 8) and not ds.is_little_endian and ds["PixelData"].VR == "OW":
        if len(raw) % 2:
            raise ValueError("DICOM 大端 OW 像素数据缺少完整字。")
        swapped = bytearray(len(raw))
        swapped[::2], swapped[1::2] = raw[1::2], raw[::2]
        raw = bytes(swapped)
    photo = str(ds.PhotometricInterpretation)
    planar = int(getattr(ds, "PlanarConfiguration", 0))
    pixels = rows * columns
    if photo == "YBR_FULL_422":
        if bits != 8 or planar != 0 or columns % 2:
            raise ValueError("未压缩 YBR_FULL_422 需要 8 位、交错通道和偶数列。")
        size = pixels * 2
    else:
        size = pixels * samples * bits // 8
    required = (pixels * samples * count + 7) // 8 if bits == 1 else size * count
    if len(raw) < required:
        raise ValueError("DICOM 像素数据不完整：需要 {} 字节，实际 {} 字节。".format(required, len(raw)))
    for frame in range(count):
        if bits == 1:
            start = frame * pixels
            yield bytes((raw[i // 8] >> (i % 8)) & 1 for i in range(start, start + pixels)), 0, photo
        elif photo == "YBR_FULL_422":
            # PS3.3 C.7.6.3.1.2: Y1 Y2 Cb Cr, shared chroma per pair.
            data = raw[frame * size:(frame + 1) * size]
            expanded = bytearray(pixels * 3)
            expanded[::6], expanded[3::6] = data[::4], data[1::4]
            expanded[1::6] = expanded[4::6] = data[2::4]
            expanded[2::6] = expanded[5::6] = data[3::4]
            yield bytes(expanded), 0, "YBR_FULL"
        else:
            data = raw[frame * size:(frame + 1) * size]
            if bits == 32 and pixel_key(ds) == "PixelData" and ds["PixelData"].VR == "OW":
                if not ds.is_little_endian and big_endian_32 == "ow":
                    # OW concatenates low 16-bit word first even in the
                    # retired big-endian transfer syntax (PS3.5 8.2).
                    # Reorder its words for stored_values' big-endian uint32
                    # reader; do not reverse sample/channel/frame order.
                    swapped = bytearray(len(data))
                    swapped[::4], swapped[1::4] = data[2::4], data[3::4]
                    swapped[2::4], swapped[3::4] = data[::4], data[1::4]
                    data = bytes(swapped)
            yield data, planar, photo


def stored_values(ds, data, compressed=False):
    key = pixel_key(ds)
    endian = "<" if compressed or ds.is_little_endian else ">"
    if key != "PixelData":
        if compressed:
            raise ValueError("DICOM 浮点像素不支持封装压缩传输语法。")
        code = "f" if key == "FloatPixelData" else "d"
        if len(data) % struct.calcsize(code):
            raise ValueError("DICOM 浮点像素字节数与位深不符。")
        return [value for value, in struct.iter_unpack(endian + code, data)]
    bits, stored = int(ds.BitsAllocated), int(ds.BitsStored)
    high = int(ds.HighBit)
    shift, mask = high + 1 - stored, (1 << stored) - 1
    signed, sign = bool(ds.PixelRepresentation), 1 << (stored - 1)
    code = {1: "B", 8: "B", 16: "H", 32: "I"}[bits]
    if len(data) % struct.calcsize(code):
        raise ValueError("DICOM 解码像素字节数与位深不符。")
    values = []
    for value, in struct.iter_unpack(endian + code, data):
        value = (value >> shift) & mask
        if signed and value & sign:
            value -= 1 << stored
        values.append(value)
    return values
