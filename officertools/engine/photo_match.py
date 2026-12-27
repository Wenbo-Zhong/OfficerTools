"""Compare displayed photo content, including orientation, colour and frames."""
from dataclasses import dataclass
import hashlib
import math

from PIL import Image, ImageStat

from .image_frames import displayed_frame
from .color_profiles import srgb_image


@dataclass(frozen=True)
class FrameSignature:
    width: int
    height: int
    ahash: int
    luma: bytes
    mean: float
    deviation: float
    chroma: bytes
    alpha_digest: bytes = b""


@dataclass(frozen=True)
class PhotoSignature:
    frames: tuple
    durations: tuple
    loop: object
    has_poster: bool = False


@dataclass(frozen=True)
class Comparison:
    """One policy for scanning, review scores and pre-cleanup revalidation."""
    mode: str = "safe"
    threshold: float = 6

    @classmethod
    def from_job(cls, job):
        mode = job.opt("comparison", "safe")
        if mode not in ("safe", "original-pixels"):
            raise ValueError("图片比较方式请选择 safe 或 original-pixels。")
        key, default, lower, upper = (
            ("similarity", 95, 1, 100) if mode == "original-pixels" else
            ("threshold", 6, 0, 256))
        message = ("原版评分阈值必须是 1～100 的整数。" if mode == "original-pixels"
                   else "相似图片距离阈值必须是 0～256 的整数。")
        try:
            value = job.number(key, default)
            if not math.isfinite(value) or not lower <= value <= upper or not value.is_integer():
                raise ValueError(message)
        except (TypeError, ValueError):
            raise ValueError(message) from None
        return cls(mode, int(value))

    def signature(self, path, checkpoint=lambda: None):
        if self.mode == "original-pixels":
            from .photo_original import signature as original_signature
            return original_signature(path, checkpoint)
        return signature(path, checkpoint)

    def score(self, first, second):
        if self.mode == "original-pixels":
            from .photo_original import comparison_score
            return comparison_score(first, second)
        return structure_similarity(first, second)

    def matches(self, first, second, checkpoint=lambda: None):
        if self.mode == "original-pixels":
            checkpoint()
            score = self.score(first, second)
            return score is not None and score >= self.threshold
        return matches(first, second, self.threshold, checkpoint)

    def validate_cleanup(self, path, keep, *, confirmed_warning=None):
        """The pair must still match. Only reversible backup can accept a warning."""
        if not self.matches(self.signature(path), self.signature(keep)):
            raise ValueError("两张图片不再满足相似条件，请重新扫描。")
        if self.mode == "original-pixels":
            reason = mismatch_reason(signature(path), signature(keep), Comparison().threshold)
            if reason and reason != confirmed_warning:
                raise ValueError(f"亮度相近，但{reason}。请在对比窗口核对后手动备份。")

    @property
    def description(self):
        if self.mode == "original-pixels":
            return ("原版亮度差评分 · 阈值 {}% · 按文件名排序，以首张未入组图片作代表；"
                    "单帧 RGB/灰度图长边超过 200 时采样为 200×200，仅比较采样后尺寸相同的图片。"
                    "评分按 0.1% 舍入，100% 也可能有差异，清理前请核对原图。").format(self.threshold)
        return "安全筛选 · 同组任意两张均需逐帧核对画面、颜色、比例和透明度。含透明像素的帧须同尺寸、同透明度。"


def display_rgba(source, index):
    """Use the same oriented, colour-managed frame in the scanner and preview."""
    frame = displayed_frame(source, index)
    rgba = frame.convert("RGBA")
    profile = frame.info.get("icc_profile")
    if not profile:
        return rgba
    # Handle palette transparency and retain the original alpha.
    mode = {"LA": "L", "RGBA": "RGB", "P": "RGB", "PA": "RGB"}.get(frame.mode, frame.mode)
    frame = srgb_image(frame.convert(mode), profile, "图片")
    frame.putalpha(rgba.getchannel("A"))
    return frame


def _alpha_digest(frame, checkpoint):
    # White compositing alone loses the difference between transparent
    # backgrounds and opaque white. Hash full-resolution alpha in strips to
    # avoid storing a second full frame or hiding a one-pixel cutout.
    alpha = frame.getchannel("A")
    if alpha.getextrema() == (255, 255):
        return b""
    digest = hashlib.sha256()
    rows = max(1, (1 << 20) // alpha.width)
    for y in range(0, alpha.height, rows):
        checkpoint()
        digest.update(alpha.crop((0, y, alpha.width, min(alpha.height, y+rows))).tobytes())
    return digest.digest()


def signature(path, checkpoint=lambda: None):
    frames, durations = [], []
    with Image.open(path) as source:
        count = getattr(source, "n_frames", 1)
        # APNG's optional default image is a poster, not a playable frame.
        # Retain its pixels for comparison, but never confuse it with a
        # playable first frame whose duration happens to be zero.
        has_poster = source.format == "PNG" and count > 1 and bool(source.info.get("default_image"))
        loop = source.info.get("loop") if count > 1 else None
        for index in range(count):
            checkpoint()
            frame = display_rgba(source, index)
            alpha_digest = _alpha_digest(frame, checkpoint)
            # Invisible RGB values must not distinguish two identical displays.
            canvas = Image.new("RGBA", frame.size, "white")
            canvas.alpha_composite(frame)
            rgb = canvas.convert("RGB")
            # Rounding this thumbnail to 8 bits before its mean comparison
            # flips many hash bits in low-contrast photos after JPEG/levels.
            small = rgb.convert("L").convert("F").resize((16, 16), Image.Resampling.LANCZOS)
            pixels = list(small.getdata())
            average = sum(pixels) / len(pixels)
            bits = 0
            for pixel in pixels:
                bits = (bits << 1) | (pixel >= average)
            luma = rgb.convert("L").resize((32, 32), Image.Resampling.LANCZOS)
            luminance = ImageStat.Stat(luma)
            colour = rgb.resize((8, 8), Image.Resampling.LANCZOS).convert("YCbCr")
            frames.append(FrameSignature(
                rgb.width, rgb.height, bits, luma.tobytes(),
                luminance.mean[0], luminance.stddev[0],
                colour.getchannel("Cb").tobytes() + colour.getchannel("Cr").tobytes(),
                alpha_digest))
            durations.append(source.info.get("duration", 0) if count > 1 else 0)
    return PhotoSignature(tuple(frames), tuple(durations), loop, has_poster)


def matches(first, second, threshold, checkpoint=lambda: None):
    """Require every displayed frame to pass all checks; threshold is 0..256."""
    return mismatch_reason(first, second, threshold, checkpoint) is None


def mismatch_reason(first, second, threshold, checkpoint=lambda: None):
    """Describe the first failed display check without changing its cutoff."""
    if (len(first.frames) != len(second.frames)
            or first.durations != second.durations or first.loop != second.loop
            or first.has_poster != second.has_poster):
        return "帧数、封面或播放时序不同"
    for a, b in zip(first.frames, second.frames):
        checkpoint()
        if a.alpha_digest != b.alpha_digest or (
                a.alpha_digest and (a.width, a.height) != (b.width, b.height)):
            return "透明度或透明图片尺寸不同"
        cross_a, cross_b = a.width * b.height, b.width * a.height
        if abs(cross_a - cross_b) > .02 * max(cross_a, cross_b):
            return "画面宽高比不同"
        if (a.ahash ^ b.ahash).bit_count() > threshold:
            return "画面结构差异较大"
        # Hashes discard brightness and colour entirely. Retain modest exposure
        # changes, but reject unrelated flat images and recoloured artwork.
        chroma_error = sum(abs(x-y) for x, y in zip(a.chroma, b.chroma)) / len(a.chroma)
        if chroma_error > 12:
            return "画面颜色差异较大"
        mean_delta = a.mean - b.mean
        if abs(mean_delta) > 32:
            return "画面平均亮度差异较大"
        scale_a, scale_b = max(8., a.deviation), max(8., b.deviation)
        if max(scale_a, scale_b) > 2 * min(scale_a, scale_b):
            return "画面对比度差异较大"
        shape_error = math.sqrt(sum(
            ((x-a.mean)/scale_a - (y-b.mean)/scale_b)**2
            for x, y in zip(a.luma, b.luma)) / len(a.luma))
        if shape_error > .18 + min(threshold, 24) * .0075:
            return "明暗分布差异较大"
    return None


def structure_similarity(first, second):
    """A descriptive hash score, not a probability that deletion is safe."""
    if len(first.frames) != len(second.frames):
        return 0.
    distance = max((a.ahash ^ b.ahash).bit_count() for a, b in zip(first.frames, second.frames))
    return 100. * (1. - distance / 256.)
