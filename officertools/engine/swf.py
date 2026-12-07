"""A small SWF 8 writer: JPEG bitmaps, clipped shapes and a looping timeline."""
import io
import math
import struct

from PIL import Image

from .common import Result, safe_stem, unique
from .pdf import parse_ranges
from .pdf.document import open_pdf, page_image


class Bits:
    def __init__(self):
        self.values = []

    def put(self, value, width):
        self.values.extend((value >> bit) & 1 for bit in range(width - 1, -1, -1))

    def bytes(self):
        values = self.values + [0] * (-len(self.values) % 8)
        return bytes(sum(values[i + j] << (7 - j) for j in range(8)) for i in range(0, len(values), 8))


def signed_width(*values):
    return max(1, max((abs(value).bit_length() + 1 for value in values), default=1))


def rect(width, height):
    bits = Bits()
    size = signed_width(width, height)
    bits.put(size, 5)
    for value in (0, width, 0, height):
        bits.put(value, size)
    return bits.bytes()


def matrix(scale=1):
    bits = Bits()
    bits.put(scale != 1, 1)
    if scale != 1:
        value = scale * 65536
        size = signed_width(value)
        bits.put(size, 5)
        bits.put(value, size)
        bits.put(value, size)
    bits.put(0, 1)  # No rotation.
    bits.put(0, 5)  # No translation.
    return bits.bytes()


def tag(code, data=b""):
    size = len(data)
    header = struct.pack("<H", code * 64 + min(63, size))
    return header + (struct.pack("<I", size) if size >= 63 else b"") + data


def bitmap_shape(shape_id, bitmap_id, width, height):
    width, height = width * 20, height * 20
    styles = b"\x01\x41" + struct.pack("<H", bitmap_id) + matrix(20) + b"\x00"
    bits = Bits()
    bits.put(1, 4)  # One fill-index bit.
    bits.put(0, 4)  # No line styles.
    bits.put(0, 1)
    bits.put(5, 5)  # MoveTo + FillStyle1.
    bits.put(1, 5)
    bits.put(0, 1)
    bits.put(0, 1)
    bits.put(1, 1)
    for dx, dy in ((width, 0), (0, height), (-width, 0), (0, -height)):
        remaining = dx or dy
        while remaining:
            delta = max(-32767, min(32767, remaining))
            size = max(2, signed_width(delta))
            bits.put(1, 1)  # Edge.
            bits.put(1, 1)  # Straight.
            bits.put(size - 2, 4)
            bits.put(0, 1)  # Axis aligned.
            bits.put(bool(dy), 1)
            bits.put(delta, size)
            remaining -= delta
    bits.put(0, 6)  # EndShape.
    return struct.pack("<H", shape_id) + rect(width, height) + styles + bits.bytes()


def to_swf(job):
    interval = job.number("interval", 4)
    dpi = int(job.number("dpi", 96))
    if not math.isfinite(interval) or not .2 <= interval <= 3600 or not 36 <= dpi <= 300:
        raise ValueError("每页时长须为 0.2～3600 秒，分辨率须为 36～300 DPI。")
    fps = 10
    repeats = round(interval * fps)
    with open_pdf(job) as document:
        pages = parse_ranges(job.opt("ranges"), len(document))
        if not pages or len(pages) * repeats > 65535 or len(pages) > 32767:
            raise ValueError("SWF 最多 65535 帧；请缩短每页时长或减少页数。")
        width = math.ceil(max(document[n].rect.width for n in pages) * dpi / 72)
        height = math.ceil(max(document[n].rect.height for n in pages) * dpi / 72)
        if width > 8192 or height > 8192:
            raise ValueError("SWF 画面最大 8192×8192 像素，请降低分辨率。")
        timeline = io.BytesIO()
        timeline.write(rect(width * 20, height * 20))
        timeline.write(struct.pack("<HH", fps * 256, len(pages) * repeats))
        timeline.write(tag(69, b"\x00\x00\x00\x00"))  # Local, non-AS3 file.
        timeline.write(tag(9, b"\xff\xff\xff"))
        for index, n in enumerate(pages):
            job.checkpoint(index * 95 / len(pages), "生成 SWF 第 {} 页".format(n + 1))
            rendered = page_image(document[n], dpi).convert("RGB")
            canvas = Image.new("RGB", (width, height), "white")
            canvas.paste(rendered, ((width - rendered.width) // 2, (height - rendered.height) // 2))
            jpeg = io.BytesIO()
            canvas.save(jpeg, format="JPEG", quality=92)
            bitmap_id, shape_id = 2 * index + 1, 2 * index + 2
            timeline.write(tag(21, struct.pack("<H", bitmap_id) + jpeg.getvalue()))
            timeline.write(tag(32, bitmap_shape(shape_id, bitmap_id, width, height)))
            # Replace depth 1 on subsequent pages; the image persists during ShowFrame.
            timeline.write(tag(26, bytes([6 if index == 0 else 7]) + struct.pack("<HH", 1, shape_id) + matrix()))
            timeline.write(tag(1) * repeats)
        timeline.write(tag(0))
    body = timeline.getvalue()
    dest = unique(job.outdir / (safe_stem(job.file()) + ".swf"))
    # JPEG content is already compressed. FWS also works with older demuxers.
    dest.write_bytes(b"FWS\x08" + struct.pack("<I", len(body) + 8) + body)
    return Result("已导出 {} 页 SWF，循环播放，每页 {:.1f} 秒。页面以图片保存；需使用兼容 SWF 的播放器。".format(
        len(pages), repeats / fps), [dest])
