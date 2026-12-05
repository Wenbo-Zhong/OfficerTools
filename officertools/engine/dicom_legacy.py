"""Explicit ACR-NEMA compatibility, without changing the source file."""


def prepare(ds):
    code = str(ds.get("RecognitionCode", "")).strip()
    if code not in ("ACR-NEMA 1.0", "ACR-NEMA 2.0"):
        raise ValueError("ACR-NEMA 兼容仅支持文件中明确标识为 ACR-NEMA 1.0/2.0 的旧影像。")
    if ds.get("CompressionCode", "NONE") != "NONE":
        raise ValueError("ACR-NEMA 兼容暂不支持旧式压缩像素。")
    if "PixelData" not in ds or "FloatPixelData" in ds or "DoubleFloatPixelData" in ds:
        raise ValueError("ACR-NEMA 兼容需要本地整数像素。")
    if int(ds.get("ImageDimensions", 2)) != 2:
        raise ValueError("ACR-NEMA 兼容仅支持二维灰度影像。")
    if int(ds.get("SamplesPerPixel", 1)) != 1:
        raise ValueError("ACR-NEMA 兼容仅支持单通道灰度影像。")
    if ds.get("PhotometricInterpretation", "MONOCHROME2") not in ("MONOCHROME1", "MONOCHROME2"):
        raise ValueError("ACR-NEMA 兼容仅支持 MONOCHROME1/2 灰度影像。")
    notes = ["已按明确选择的 ACR-NEMA 兼容模式读取旧影像。"]
    for key, value in (("SamplesPerPixel", 1), ("PhotometricInterpretation", "MONOCHROME2")):
        if key not in ds:
            setattr(ds, key, value)
            notes.append("文件缺少 {}，兼容模式使用 {}。".format(key, value))
    # These optional DS values are often present with zero length in ACR files.
    # Remove only empty values; malformed or half-present pairs still fail in
    # the regular display path rather than inventing a transform or a window.
    empty = [key for key in ("RescaleSlope", "RescaleIntercept", "WindowWidth", "WindowCenter")
             if key in ds and ds[key].value in (None, "")]
    for key in empty:
        del ds[key]
    if empty:
        notes.append("忽略旧文件中空值的显示参数：" + "、".join(empty) + "。")
    return notes
