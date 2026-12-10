"""Enhanced US color pipeline, PS3.3 C.7.6.23 and PS3.17 Annex QQ."""
import io
import math

from PIL import Image, ImageCms

from .dicom_display import byte, frame_settings, lookup, presentation, select, table, window_levels
from .dicom_enhanced_frames import combine, groups, one
from .dicom_pixels import stored_values
from .dicom_supplemental import lossless_pixels


PATHS = ("PRIMARY_PVALUES", "PRIMARY_SINGLE", "SECONDARY_SINGLE", "SECONDARY_HIGH", "SECONDARY_LOW")


def lut(ds, item, color):
    values, first, depth = table(ds, item, color + "PaletteColorLookupTableDescriptor",
                                 color + "PaletteColorLookupTableData")
    if first != 0:
        raise ValueError("DICOM 增强调色板的首个输入值必须为 0。")
    if depth not in ((8,) if color == "Alpha" else (8, 16)):
        raise ValueError("DICOM 增强调色板 RGB 表项必须为 8/16 位，Alpha 表项必须为 8 位。")
    return values, depth


class Palette:
    def __init__(self, ds, item):
        self.rgb = str(item.get("RGBLUTTransferFunction", ""))
        self.alpha = str(item.get("AlphaLUTTransferFunction", ""))
        if self.rgb not in ("EQUAL_RGB", "TABLE") or self.alpha not in ("NONE", "IDENTITY", "TABLE"):
            raise ValueError("DICOM 增强调色板 RGB 或 Alpha 传递函数无效。")
        self.channels = [lut(ds, item, color) for color in ("Red", "Green", "Blue")] if self.rgb == "TABLE" else []
        if self.channels and len({(len(values), depth) for values, depth in self.channels}) != 1:
            raise ValueError("DICOM 增强调色板 RGB 表的长度和位深不一致。")
        self.alpha_table = lut(ds, item, "Alpha") if self.alpha == "TABLE" else None
        if self.channels and self.alpha_table and len(self.channels[0][0]) != len(self.alpha_table[0]):
            raise ValueError("DICOM 增强调色板 RGB 与 Alpha 表的长度必须一致。")

    def apply(self, indices, bits):
        maximum = (1 << bits) - 1
        if self.channels:
            channels = [[value / ((1 << depth) - 1) for value in lookup(indices, values, 0)]
                        for values, depth in self.channels]
            rgb = list(zip(*channels))
        else:
            rgb = [(value / maximum,) * 3 for value in indices]
        if self.alpha_table:
            values, depth = self.alpha_table
            alpha = lookup(indices, values, 0)
        elif self.alpha == "IDENTITY":
            alpha, depth = indices, bits
        else:
            alpha, depth = None, 0
        return rgb, alpha, depth


class Weight:
    def __init__(self, ds, number):
        item = one(ds.get("BlendingLUT{}Sequence".format(number)), "混合权重 {}".format(number))
        self.function = str(item.get("BlendingLUT{}TransferFunction".format(number), ""))
        allowed = ("CONSTANT", "ALPHA_1", "ALPHA_2", "TABLE") + (("ONE_MINUS",) if number == 2 else ())
        if self.function not in allowed:
            raise ValueError("DICOM 增强调色板混合权重函数无效。")
        self.constant, self.table = None, None
        if self.function == "CONSTANT":
            self.constant = float(item.get("BlendingWeightConstant", float("nan")))
            if not math.isfinite(self.constant) or not 0 <= self.constant <= 1:
                raise ValueError("DICOM 增强调色板混合权重必须是 0～1 的有限数。")
        elif self.function == "TABLE":
            self.table = table(ds, item, "BlendingLookupTableDescriptor", "BlendingLookupTableData")
            if self.table[1] != 0:
                raise ValueError("DICOM 增强调色板混合权重表的首个输入值必须为 0。")

    def apply(self, primary, secondary, count, first_weight=None):
        if self.function == "CONSTANT":
            return [self.constant] * count
        if self.function == "ONE_MINUS":
            return [1 - value for value in first_weight]
        alpha1, bits1 = primary[1:]
        alpha2, bits2 = secondary[1:]
        if self.function in ("ALPHA_1", "ALPHA_2"):
            values, bits = (alpha1, bits1) if self.function == "ALPHA_1" else (alpha2, bits2)
            if values is None:
                raise ValueError("DICOM 增强调色板混合权重引用了缺失的 Alpha 输入。")
            return [value / ((1 << bits) - 1) for value in values]
        if alpha1 is None or alpha2 is None:
            raise ValueError("DICOM 增强调色板混合权重表需要两侧 Alpha 输入。")
        if bits1 + bits2 > 16:
            raise ValueError("DICOM 增强调色板混合权重表的 Alpha 索引合计不能超过 16 位。")
        values, _, depth = self.table
        indices = [(high << bits2) | low for high, low in zip(alpha1, alpha2)]
        return [value / ((1 << depth) - 1) for value in lookup(indices, values, 0)]


class Plan:
    def __init__(self, ds, count, job):
        if job.opt("display-profile", "standard") != "standard":
            raise ValueError("DICOM 原版灰度兼容方式不支持增强调色板，请使用标准显示。")
        self.ds, self.count = ds, count
        self.compressed = ds.file_meta.TransferSyntaxUID.is_compressed
        lossless_pixels(ds, "增强调色板")
        self.assignments, self.paths = {}, {}
        sequence = ds.get("DataFrameAssignmentSequence") or []
        if not 1 <= len(sequence) <= 3:
            raise ValueError("DICOM 增强调色板需要 1～3 个数据帧路径分派。")
        for item in sequence:
            kind, path = str(item.get("DataType", "")), str(item.get("DataPathAssignment", ""))
            if not kind or path not in PATHS or kind in self.assignments or path in self.paths:
                raise ValueError("DICOM 增强调色板数据类型或路径缺失、重复或无效。")
            self.assignments[kind], self.paths[path] = item, kind
            bits = int(item.get("BitsMappedToColorLookupTable", int(ds.BitsStored)))
            if not 1 <= bits <= int(ds.BitsStored):
                raise ValueError("DICOM 增强调色板映射位数必须为 1～BitsStored。")
        paths = set(self.paths)
        self.gray = paths == {"PRIMARY_PVALUES"}
        if ("PRIMARY_PVALUES" in paths and not self.gray
                or ("SECONDARY_HIGH" in paths) != ("SECONDARY_LOW" in paths)
                or "SECONDARY_SINGLE" in paths and "SECONDARY_HIGH" in paths):
            raise ValueError("DICOM 增强调色板路径组合无效。")
        self.groups = groups(ds, count, self.assignments)
        for frame in range(count):
            modality = frame_settings(ds, frame, "PixelValueTransformationSequence")
            if (modality.get("ModalityLUTSequence")
                    or float(modality.get("RescaleSlope", 1)) != 1
                    or float(modality.get("RescaleIntercept", 0)) != 0):
                raise ValueError("DICOM 增强调色板目前需要增强超声的恒等模态变换。")
        self.palettes, self.weights, self.transform = {}, [], None
        if self.gray:
            return
        for item in ds.get("EnhancedPaletteColorLookupTableSequence") or []:
            path = str(item.get("DataPathID", ""))
            if path not in ("PRIMARY", "SECONDARY") or path in self.palettes:
                raise ValueError("DICOM 增强调色板调色路径缺失、重复或无效。")
            self.palettes[path] = Palette(ds, item)
        expected = set()
        if "PRIMARY_SINGLE" in paths:
            expected.add("PRIMARY")
        if paths & {"SECONDARY_SINGLE", "SECONDARY_HIGH"}:
            expected.add("SECONDARY")
        if set(self.palettes) != expected:
            raise ValueError("DICOM 增强调色板调色表与数据路径不一致。")
        self.weights = [Weight(ds, number) for number in (1, 2)]
        profile = ds.get("ICCProfile")
        if not isinstance(profile, bytes) or not profile:
            raise ValueError("DICOM 增强调色板缺少 ICC 色彩配置。")
        try:
            source = ImageCms.ImageCmsProfile(io.BytesIO(profile))
            target = ImageCms.createProfile("sRGB")
            self.transform = ImageCms.buildTransform(source, target, "RGB", "RGB")
        except (OSError, ValueError, ImageCms.PyCMSError) as error:
            raise ValueError("DICOM 增强调色板 ICC 色彩配置无效或不是可用的 RGB 配置。") from error

    def input(self, kind, values, job):
        item = self.assignments[kind]
        maximum = (1 << int(self.ds.BitsStored)) - 1
        mode = job.opt("voi-mode", "auto")
        if mode not in ("auto", "window", "lut"):
            raise ValueError("DICOM 增强调色板请使用文件显示设置、窗口或 VOI 查找表；不能按观测范围重排颜色索引。")
        preset = job.number("voi-preset", 1)
        if not math.isfinite(preset) or preset < 1 or preset != int(preset):
            raise ValueError("DICOM 显示预设序号必须为正整数。")
        index = int(preset) - 1
        width = job.number("window-width", 0)
        if not math.isfinite(width) or width < 0:
            raise ValueError("DICOM 手动窗宽必须大于 0，或填 0 使用文件设置。")
        if width:
            levels = window_levels(values, width, job.number("window-center", 0), "LINEAR")
            values = [round(level * maximum) for level in levels]
        elif mode == "lut" or mode == "auto" and item.get("VOILUTSequence"):
            sequence = item.get("VOILUTSequence") or []
            if not 0 <= index < len(sequence):
                raise ValueError("DICOM 增强调色板缺少选定的 VOI 查找表。")
            entries, first, depth = table(self.ds, sequence[index])
            values = [round(value * maximum / ((1 << depth) - 1)) for value in lookup(values, entries, first)]
        elif mode == "window" or mode == "auto" and ("WindowWidth" in item or "WindowCenter" in item):
            levels = window_levels(values, select(item, "WindowWidth", index),
                                   select(item, "WindowCenter", index),
                                   str(item.get("VOILUTFunction", "LINEAR")).upper())
            values = [round(level * maximum) for level in levels]
        bits = (int(self.ds.BitsStored) if item.DataPathAssignment == "PRIMARY_PVALUES" else
                int(item.get("BitsMappedToColorLookupTable", int(self.ds.BitsStored))))
        shift = int(self.ds.BitsStored) - bits
        return [value >> shift for value in values], bits

    def path(self, name, values, job):
        if name + "_SINGLE" in self.paths:
            kind = self.paths[name + "_SINGLE"]
            indices, bits = self.input(kind, values[kind], job)
        elif name == "SECONDARY" and "SECONDARY_HIGH" in self.paths:
            high_kind, low_kind = self.paths["SECONDARY_HIGH"], self.paths["SECONDARY_LOW"]
            high, high_bits = self.input(high_kind, values[high_kind], job)
            low, low_bits = self.input(low_kind, values[low_kind], job)
            indices, bits = [(hi << low_bits) | lo for hi, lo in zip(high, low)], high_bits + low_bits
            if bits > 16:
                raise ValueError("DICOM 增强调色板高低数据路径的索引合计不能超过 16 位。")
        else:
            return [(0., 0., 0.)] * len(next(iter(values.values()))), None, 0
        return self.palettes[name].apply(indices, bits)

    def render_block(self, values, size, job):
        if self.gray:
            kind = self.paths["PRIMARY_PVALUES"]
            indices, bits = self.input(kind, values[kind], job)
            return presentation(self.ds, [value / ((1 << bits) - 1) for value in indices], "MONOCHROME2", size)
        primary, secondary = self.path("PRIMARY", values, job), self.path("SECONDARY", values, job)
        count = size[0] * size[1]
        weight1 = self.weights[0].apply(primary, secondary, count)
        weight2 = self.weights[1].apply(primary, secondary, count, weight1)
        # Resolve binary floating noise at byte half-way values, after all
        # high-depth products and sums; never quantize either input first.
        pixels = bytes(byte(round((left * first + right * second) * 255, 12))
                       for rgb1, rgb2, first, second in zip(primary[0], secondary[0], weight1, weight2)
                       for left, right in zip(rgb1, rgb2))
        return ImageCms.applyTransform(Image.frombytes("RGB", size, pixels), self.transform)

    def render(self, raw, job):
        """Process at most 65,536 pixels at once, with no full-frame lists."""
        columns, rows = int(self.ds.Columns), int(self.ds.Rows)
        image = Image.new("L" if self.gray else "RGB", (columns, rows))
        byte_width = int(self.ds.BitsAllocated) // 8
        row_step = max(1, 65536 // columns)
        for row in range(0, rows, row_step):
            height = min(row_step, rows - row)
            job.checkpoint()
            start, end = row * columns * byte_width, (row + height) * columns * byte_width
            values = {kind: stored_values(self.ds, data[start:end], self.compressed)
                      for kind, data in raw.items()}
            block = self.render_block(values, (columns, height), job)
            image.paste(block, (0, row))
            image.info.update(block.info)
        return image

    def images(self, frames, job):
        return combine(self.ds, frames, self, job)
