"""DCM2JPG gray JPEG rules checked against actual original quality/scale exports.

AAN uses float constants, float temporaries and float workspace stores. The
quantized product is stored as float before the final offset and truncation.
Pillow supplies standard quality tables/header; all coefficients and entropy
bytes are computed here, including original MCU dummy blocks at image edges.

Based in part on IJG 6b jfdctflt.c/jcdctmgr.c/jccoefct.c.
Copyright (C) 1994-1996, Thomas G. Lane. Modified as NumPy row batches with
explicit float stores and Python entropy writing; original terms and README
are preserved in packaging/licenses/jpeg-6b/README.
"""
import io

import numpy as np
from PIL import Image


ZIGZAG = (0, 1, 8, 16, 9, 2, 3, 10, 17, 24, 32, 25, 18, 11, 4, 5,
          12, 19, 26, 33, 40, 48, 41, 34, 27, 20, 13, 6, 7, 14, 21, 28,
          35, 42, 49, 56, 57, 50, 43, 36, 29, 22, 15, 23, 30, 37, 44, 51,
          58, 59, 52, 45, 38, 31, 39, 46, 53, 60, 61, 54, 47, 55, 62, 63)


def header(size, quality=80):
    stream = io.BytesIO()
    Image.new("RGB", (8, 8)).save(stream, format="JPEG", quality=quality,
                                 subsampling=2, optimize=False, progressive=False)
    data = bytearray(stream.getvalue())
    position, tables, quantization = 2, {}, None
    while position < len(data):
        if data[position] != 255:
            break
        marker = data[position + 1]
        length = int.from_bytes(data[position + 2:position + 4], "big")
        start = position + 4
        payload = data[start:position + 2 + length]
        position += 2 + length
        if marker == 0xc0:
            if payload[0] != 8 or payload[5:] != bytes((3, 1, 34, 0, 2, 17, 1, 3, 17, 1)):
                raise ValueError("原版 JPEG 编码需要标准 8 位、4:2:0 显示参数。")
            data[start + 1:start + 5] = size[1].to_bytes(2, "big") + size[0].to_bytes(2, "big")
        elif marker == 0xdb:
            index = 0
            while index < len(payload):
                info = payload[index]
                if info >> 4:
                    raise ValueError("原版 JPEG 编码需要 8 位量化表。")
                if info == 0:
                    quantization = [0] * 64
                    for natural, value in zip(ZIGZAG, payload[index + 1:index + 65]):
                        quantization[natural] = value
                index += 65
        elif marker == 0xc4:
            index = 0
            while index < len(payload):
                info = payload[index]
                counts = payload[index + 1:index + 17]
                symbols = payload[index + 17:index + 17 + sum(counts)]
                code, offset, table = 0, 0, {}
                for bits, count in enumerate(counts, 1):
                    for _ in range(count):
                        table[symbols[offset]] = (code, bits)
                        offset += 1
                        code += 1
                    code <<= 1
                tables[(info >> 4, info & 15)] = table
                index += 17 + sum(counts)
        elif marker == 0xda:
            if (payload != bytes((3, 1, 0, 2, 17, 3, 17, 0, 63, 0))
                    or not quantization or set(tables) != {(0, 0), (1, 0), (0, 1), (1, 1)}):
                raise ValueError("原版 JPEG 编码需要标准基线扫描与 Huffman 表。")
            return bytes(data[:position]), quantization, tables
    raise ValueError("原版 JPEG 编码未取得完整显示参数。")


def transform(data, axis):
    values = np.moveaxis(data, axis, -1).astype(np.float32)
    result = np.empty_like(values, dtype=np.float32)
    c4, c6, c2_minus_c6, c2_plus_c6 = (
        np.float32(value) for value in (.707106781, .382683433, .541196100, 1.306562965))
    tmp0, tmp7 = values[..., 0] + values[..., 7], values[..., 0] - values[..., 7]
    tmp1, tmp6 = values[..., 1] + values[..., 6], values[..., 1] - values[..., 6]
    tmp2, tmp5 = values[..., 2] + values[..., 5], values[..., 2] - values[..., 5]
    tmp3, tmp4 = values[..., 3] + values[..., 4], values[..., 3] - values[..., 4]
    tmp10, tmp13 = tmp0 + tmp3, tmp0 - tmp3
    tmp11, tmp12 = tmp1 + tmp2, tmp1 - tmp2
    result[..., 0], result[..., 4] = tmp10 + tmp11, tmp10 - tmp11
    z1 = (tmp12 + tmp13) * c4
    result[..., 2], result[..., 6] = tmp13 + z1, tmp13 - z1
    tmp10, tmp11, tmp12 = tmp4 + tmp5, tmp5 + tmp6, tmp6 + tmp7
    z5 = (tmp10 - tmp12) * c6
    z2, z4, z3 = c2_minus_c6 * tmp10 + z5, c2_plus_c6 * tmp12 + z5, tmp11 * c4
    z11, z13 = tmp7 + z3, tmp7 - z3
    result[..., 5], result[..., 3] = z13 + z2, z13 - z2
    result[..., 1], result[..., 7] = z11 + z4, z11 - z4
    return np.moveaxis(result, -1, axis)


def coefficients(image, table):
    pixels = np.asarray(image, dtype=np.float32) - 128
    height, width = pixels.shape
    rows, columns = (height + 7) // 8, (width + 7) // 8
    pixels = np.pad(pixels, ((0, rows * 8 - height), (0, columns * 8 - width)), mode="edge")
    blocks = pixels.reshape(rows, 8, columns, 8).transpose(0, 2, 1, 3).copy()
    transformed = transform(transform(blocks, -1), -2)
    factors = np.asarray([1, 1.387039845, 1.306562965, 1.175875602,
                          1, .785694958, .541196100, .275899379], dtype=np.float64)
    quantization = np.asarray(table, dtype=np.float64).reshape(8, 8)
    divisors = (1 / (quantization * factors[:, None] * factors[None, :] * 8)).astype(np.float32)
    # Keep this store: omitting it produces 40 coefficient errors in Demo.
    scaled = (transformed.astype(np.float64) * divisors.astype(np.float64)).astype(np.float32)
    return (np.trunc(scaled.astype(np.float64) + 16384.5).astype(np.int32) - 16384).reshape(rows, columns, 64)


class Bits:
    def __init__(self):
        self.buffer = 0
        self.count = 0
        self.output = bytearray()

    def put(self, value, count):
        self.buffer = (self.buffer << count) | value
        self.count += count
        while self.count >= 8:
            self.count -= 8
            value = (self.buffer >> self.count) & 255
            self.output.append(value)
            if value == 255:
                self.output.append(0)
        self.buffer &= (1 << self.count) - 1

    def finish(self):
        if self.count:
            count = 8 - self.count
            self.put((1 << count) - 1, count)
        return bytes(self.output)


def encode(image, job, quality=80):
    if image.mode != "L":
        raise ValueError("原版 JPEG 编码只支持已确认的 8 位灰度显示结果。")
    if min(image.size) < 1 or max(image.size) > 65500:
        raise ValueError("JPEG 边长需为 1～65,500 像素，请降低缩放比例。")
    if isinstance(quality, bool) or not isinstance(quality, int) or not 5 <= quality <= 95:
        raise ValueError("JPEG 质量须为 5～95 的整数。")
    envelope, quantization, tables = header(image.size, quality)
    bits = Bits()
    previous = [0, 0, 0]

    def block(data, component):
        table_id = int(component != 0)
        difference = int(data[0]) - previous[component]
        previous[component] = int(data[0])
        size = abs(difference).bit_length()
        bits.put(*tables[(0, table_id)][size])
        if size:
            bits.put(difference if difference >= 0 else (1 << size) + difference - 1, size)
        zeroes = 0
        for position in ZIGZAG[1:]:
            value = int(data[position])
            if not value:
                zeroes += 1
                continue
            while zeroes >= 16:
                bits.put(*tables[(1, table_id)][240])
                zeroes -= 16
            size = abs(value).bit_length()
            bits.put(*tables[(1, table_id)][zeroes * 16 + size])
            bits.put(value if value >= 0 else (1 << size) + value - 1, size)
            zeroes = 0
        if zeroes:
            bits.put(*tables[(1, table_id)][0])

    # Compute only one MCU row at a time; temporary arrays don't grow with height.
    empty = [0] * 64
    for top in range(0, image.height, 16):
        job.checkpoint(top * 100 / image.height, "原版 JPEG 编码，第 {} / {} 行".format(top + 1, image.height))
        strip = image.crop((0, top, image.width, min(top + 16, image.height)))
        data = coefficients(strip, quantization)
        rows, columns = data.shape[:2]
        for x in range(0, columns, 2):
            for dy, dx in ((0, 0), (0, 1), (1, 0), (1, 1)):
                if dy < rows and x + dx < columns:
                    block(data[dy, x + dx], 0)
                else:
                    block([previous[0]] + [0] * 63, 0)
            block(empty, 1)
            block(empty, 2)
    return envelope + bits.finish() + b"\xff\xd9"
