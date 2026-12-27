"""Export unsigned stored samples without the display pipeline or downsampling."""
from array import array
from pathlib import Path
import shutil
import struct
import sys
import tempfile

from PIL import Image
from pydicom.uid import JPEG2000Lossless, RLELossless

from .common import Result, find_tool, run_cmd, safe_stem, unique
from .dicom_pixels import native_frames, parameters, stored_values
from .dicom_supplemental import ENHANCED_KEYS, pixel_presentation


def _validate_options(job):
    if job.opt("fmt", "png") != "png" or job.opt("display-profile", "standard") != "standard":
        raise ValueError("原始值 16 位 PNG 仅适用于 standard 和 PNG，请关闭原版兼容或 JPEG。")
    if (job.number("scale", 100) != 100 or job.opt("scale-filter", "lanczos") != "lanczos"
            or job.opt("voi-mode", "auto") != "auto" or job.number("voi-preset", 1) != 1
            or job.number("window-width") != 0 or job.number("window-center") != 0
            or job.flag("show-overlays") or job.opt("overlay-origin")
            or job.opt("overlay-color", "#FFFF00").upper() != "#FFFF00"
            or job.number("jpeg-quality", 80) != 80 or job.flag("acr-nema")
            or job.opt("big-endian-32", "ow") != "ow"):
        raise ValueError("原始值 16 位 PNG 保留存储值，请使用 100% 原尺寸，关闭覆盖层并恢复其余显示选项默认值。")


def _chunks(ds, packet, compressed, pixels, samples, job):
    """Unpack HighBit once, interleave RGB in bounded chunks and emit BE words."""
    data, planar, photo = packet
    if len(data) != pixels*samples*2 or (samples == 3 and photo != "RGB"):
        raise ValueError("原始值导出要求完整的 16 位灰度或 RGB 数据帧。")
    step = 32768
    for start in range(0, pixels, step):
        job.checkpoint()
        stop = min(start+step, pixels)
        if samples == 3 and planar:
            words = array("H", [0]) * ((stop-start)*3)
            for channel in range(3):
                base = pixels*channel
                plane = data[2*(base+start):2*(base+stop)]
                words[channel::3] = array("H", stored_values(ds, plane, compressed))
        else:
            part = data[2*samples*start:2*samples*stop]
            words = array("H", stored_values(ds, part, compressed))
        if sys.byteorder == "little":
            words.byteswap()
        yield words.tobytes()


def _check_png(path, width, height, samples):
    # Pillow loads RGB16 as RGB8. Check the encoded IHDR before using it
    # for chunk/CRC validation, and never decode/re-save its display pixels.
    with path.open("rb") as stream:
        header = stream.read(26)
    if header != (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" +
                  struct.pack(">IIBB", width, height, 16, 2 if samples == 3 else 0)):
        raise ValueError("导出的 PNG 尺寸、位深或颜色类型不符。")
    with Image.open(path) as image:
        image.verify()


def export(ds, job):
    _validate_options(job)
    rows, cols, bits, samples, count = parameters(ds)
    if (bits != 16 or "PixelData" not in ds or not 9 <= int(ds.BitsStored) <= 16
            or int(ds.PixelRepresentation)):
        raise ValueError("原始值 PNG 需要 16 位容器、9～16 位有效精度的无符号整数。")
    if rows*cols > 100_000_000:
        raise ValueError("原始值 PNG 每帧不能超过一亿像素。")
    syntax = ds.file_meta.TransferSyntaxUID
    photo = str(ds.PhotometricInterpretation)
    if (any(key in ds for key in ENHANCED_KEYS)
            or photo not in ("MONOCHROME1", "MONOCHROME2", "RGB")
            and not (photo == "YBR_RCT" and syntax == JPEG2000Lossless)):
        raise ValueError("原始值 PNG 仅支持灰度、RGB 和可逆 JPEG 2000 的 YBR_RCT，不支持调色板或颜色近似转换。")
    if syntax.is_compressed:
        from .dicom_decode import decoded_frames
        if syntax != RLELossless and not (samples == 3 and syntax == JPEG2000Lossless):
            raise ValueError("原始值 PNG 仅支持未压缩、RLE 或可逆彩色 JPEG 2000。")
        frames = decoded_frames(ds, job)
    else:
        if len(ds.PixelData) != rows*cols*samples*count*2:
            raise ValueError("原始值 PNG 要求像素长度与声明帧数完全一致。")
        frames = native_frames(ds)
    encoder = find_tool(["ffmpeg"])
    if not encoder:
        raise RuntimeError("原始值 16 位 PNG 需要 FFmpeg，请使用完整发布包。")
    fmt = "rgb48be" if samples == 3 else "gray16be"
    staged, outputs = [], []
    with tempfile.TemporaryDirectory(prefix="dicom-png16-", dir=job.outdir) as folder:
        for n, packet in enumerate(frames):
            job.checkpoint(n*100/count, f"原始值导出第 {n+1} / {count} 帧")
            if samples == 1 and pixel_presentation(ds, n) == "COLOR":
                raise ValueError("原始值 PNG 不支持补充调色板。")
            path = Path(folder) / f"{n+1:03d}.png"
            run_cmd([encoder, "-v", "error", "-nostdin", "-xerror", "-f", "rawvideo",
                     "-pixel_format", fmt, "-video_size", f"{cols}x{rows}", "-i", "pipe:0",
                     "-frames:v", "1", "-c:v", "png", "-pix_fmt", fmt, "-pred", "none", str(path)],
                    input_chunks=_chunks(ds, packet, syntax.is_compressed, rows*cols, samples, job))
            _check_png(path, cols, rows, samples)
            staged.append(path)
        if len(staged) != count:
            raise ValueError("DICOM 原始值解码帧数与声明不符。")
        stem = safe_stem(job.file())
        for path in staged:
            job.checkpoint()
            dest = unique(job.outdir / f"{stem}_stored16_{path.name}")
            with path.open("rb") as source, dest.open("xb") as target:
                shutil.copyfileobj(source, target)
            outputs.append(dest)
    message = (f"已按存储顺序导出 {count} 帧 16 位 PNG，有效精度 {ds.BitsStored} 位。"
               "保留无符号样本值和填充值，不拉伸、不反转，未应用斜率、截距、窗宽窗位、查找表、"
               "ICC 或覆盖层。不包含 DICOM 元数据。有效位数较少时显示会偏暗。")
    if photo == "YBR_RCT":
        message += " 可逆颜色变换已还原为 RGB。"
    return Result(message, outputs)
