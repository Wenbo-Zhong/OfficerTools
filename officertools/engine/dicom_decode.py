"""Decode encapsulated DICOM frames without NumPy or BLAS DLLs."""
import io
from pathlib import Path
import struct
import tempfile

from PIL import Image
from pydicom.encaps import generate_pixel_data_frame

from .common import find_tool, run_cmd


def unpack_segment(encoded, expected):
    output = bytearray()
    index = 0
    while index < len(encoded) and len(output) < expected:
        control = encoded[index]
        index += 1
        if control < 128:
            count = control + 1
            if index + count > len(encoded):
                raise ValueError("DICOM RLE 字面数据不完整。")
            output.extend(encoded[index:index+count])
            index += count
        elif control > 128:
            if index == len(encoded):
                raise ValueError("DICOM RLE 重复数据不完整。")
            output.extend(encoded[index:index+1] * (257-control))
            index += 1
    if len(output) != expected:
        raise ValueError("DICOM RLE 解码后的像素数不符。")
    return output


def decode_rle(encoded, rows, columns, samples, bits):
    if len(encoded) < 64:
        raise ValueError("DICOM RLE 帧头不完整。")
    header = struct.unpack("<16I", encoded[:64])
    segments, count = header[0], rows*columns
    byte_width = bits//8
    if segments != samples*byte_width or not 1 <= segments <= 15:
        raise ValueError("DICOM RLE 通道数与图像参数不符。")
    offsets = list(header[1:segments+1]) + [len(encoded)]
    if offsets[0] < 64 or any(a >= b for a, b in zip(offsets, offsets[1:])):
        raise ValueError("DICOM RLE 段偏移无效。")
    output = bytearray(count*samples*byte_width)
    for sample in range(samples):
        for byte in range(byte_width):
            index = sample*byte_width + byte
            segment = unpack_segment(encoded[offsets[index]:offsets[index+1]], count)
            start = sample*count*byte_width + byte_width-1-byte
            output[start:start+count*byte_width:byte_width] = segment
    return bytes(output)


def jpeg_precision(encoded):
    index = 2
    sof = {0xc0, 0xc1, 0xc2, 0xc3, 0xc5, 0xc6, 0xc7, 0xc9, 0xca, 0xcb, 0xcd, 0xce, 0xcf, 0xf7}
    while index + 4 < len(encoded):
        if encoded[index] != 255:
            break
        marker = encoded[index+1]
        if marker in sof:
            return encoded[index+4]
        if marker in (0xda, 0xd9):
            break
        length = int.from_bytes(encoded[index+2:index+4], "big")
        if length < 2:
            break
        index += length+2
    return None


def decode_image(encoded, ds, job):
    samples, bits = int(ds.SamplesPerPixel), int(ds.BitsAllocated)
    rows, columns = int(ds.Rows), int(ds.Columns)
    j2k = encoded[:4] == b"\xff\x4f\xff\x51"
    precision = (encoded[42] & 127)+1 if j2k and len(encoded) > 42 else jpeg_precision(encoded)
    signed_j2k = bool(encoded[42] & 128) if j2k and len(encoded) > 42 else False
    used_ffmpeg = False
    try:
        with Image.open(io.BytesIO(encoded)) as decoded:
            layers = getattr(decoded, "layer", [])
            subsampled = len(layers) == 3 and len({(item[1], item[2]) for item in layers}) > 1
            raw_rgb = (samples == 3 and decoded.format == "JPEG"
                       and str(ds.PhotometricInterpretation) == "RGB"
                       and "adobe_transform" not in decoded.info and not subsampled)
            if raw_rgb:
                # DICOM RGB may contain three JPEG channels without a YCbCr
                # transform. Ask Pillow for the channels without conversion.
                # Unequal JPEG component sampling, however, encodes chroma
                # subsampling even in legacy files incorrectly labelled RGB.
                decoded.draft("YCbCr", (columns, rows))
            decoded.load()
            if decoded.size != (columns, rows):
                raise ValueError("压缩 DICOM 的尺寸与数据集不符。")
            if samples == 3:
                if bits != 8:
                    raise ValueError("压缩彩色 DICOM 需要 8 位通道。")
                return (decoded.tobytes() if raw_rgb else decoded.convert("RGB").tobytes()), "RGB"
            if bits == 8:
                values = list(decoded.convert("L").getdata())
            elif decoded.mode.startswith("I"):
                values = list(decoded.getdata())
            else:
                raise ValueError("解码器未返回所需的 16 位灰度。")
    except Image.DecompressionBombError as exc:
        raise ValueError("压缩 DICOM 图像尺寸异常，无法安全解码；请检查原文件是否完整。") from exc
    except (OSError, SyntaxError):
        decoder = find_tool(["ffmpeg"])
        if not decoder:
            raise RuntimeError("此压缩 DICOM 需要 FFmpeg 解码，请使用完整发布包。")
        with tempfile.TemporaryDirectory(prefix="officertools-dicom-") as folder:
            source, output = Path(folder)/"frame.bin", Path(folder)/"pixels.raw"
            source.write_bytes(encoded)
            fmt = "rgb24" if samples == 3 else "gray16le" if bits == 16 else "gray"
            job.checkpoint()
            run_cmd([decoder, "-v", "error", "-y", "-i", str(source), "-frames:v", "1",
                     "-pix_fmt", fmt, "-f", "rawvideo", str(output)])
            raw = output.read_bytes()
        if len(raw) != rows*columns*samples*(bits//8):
            raise ValueError("压缩 DICOM 解码后的像素数不符。")
        if samples == 3:
            return raw, "RGB"
        values = [value for value, in struct.iter_unpack("<H" if bits == 16 else "B", raw)]
        used_ffmpeg = True
    if len(values) != rows*columns:
        raise ValueError("压缩 DICOM 灰度像素数不符。")
    precision = precision or int(ds.BitsStored)
    if not 1 <= precision <= bits:
        raise ValueError("压缩图像精度与 BitsAllocated 不符。")
    # Pillow's JPEG 2000 decoder maps samples into an unsigned 8/16-bit
    # display container. FFmpeg similarly aligns high-depth JPEG samples.
    if j2k or used_ffmpeg:
        shift = bits-precision
        offset = 1 << (bits-1) if signed_j2k else 0
        values = [(value-offset) >> shift for value in values]
    mask = (1 << bits)-1
    if bits == 8:
        return bytes(value & mask for value in values), str(ds.PhotometricInterpretation)
    return b"".join(struct.pack("<H", value & mask) for value in values), str(ds.PhotometricInterpretation)


def decoded_frames(ds, job):
    count = int(getattr(ds, "NumberOfFrames", 1))
    uid = str(ds.file_meta.TransferSyntaxUID)
    for index, encoded in enumerate(generate_pixel_data_frame(ds.PixelData, count)):
        if index >= count:
            raise ValueError("DICOM 封装帧数超过声明数量。")
        job.checkpoint(index*100/count, "解码第 {} / {} 帧".format(index+1, count))
        if uid == "1.2.840.10008.1.2.5":
            data = decode_rle(encoded, int(ds.Rows), int(ds.Columns), int(ds.SamplesPerPixel), int(ds.BitsAllocated))
            yield data, 1, str(ds.PhotometricInterpretation)
        else:
            data, photometric = decode_image(encoded, ds, job)
            yield data, 0, photometric
