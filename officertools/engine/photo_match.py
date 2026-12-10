"""Compare displayed photo content, including orientation, colour and frames."""
from dataclasses import dataclass
import math

from PIL import Image, ImageStat

from .image_frames import displayed_frame


@dataclass(frozen=True)
class FrameSignature:
    width: int
    height: int
    ahash: int
    luma: bytes
    mean: float
    deviation: float
    chroma: bytes


@dataclass(frozen=True)
class PhotoSignature:
    frames: tuple
    durations: tuple
    loop: object


def signature(path, checkpoint=lambda: None):
    frames, durations = [], []
    with Image.open(path) as source:
        count = getattr(source, "n_frames", 1)
        loop = source.info.get("loop") if count > 1 else None
        for index in range(count):
            checkpoint()
            frame = displayed_frame(source, index).convert("RGBA")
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
                colour.getchannel("Cb").tobytes() + colour.getchannel("Cr").tobytes()))
            durations.append(source.info.get("duration", 0) if count > 1 else 0)
    return PhotoSignature(tuple(frames), tuple(durations), loop)


def matches(first, second, threshold, checkpoint=lambda: None):
    """Require every displayed frame to pass all checks; threshold is 0..256."""
    if (len(first.frames) != len(second.frames)
            or first.durations != second.durations or first.loop != second.loop):
        return False
    for a, b in zip(first.frames, second.frames):
        checkpoint()
        cross_a, cross_b = a.width * b.height, b.width * a.height
        if abs(cross_a - cross_b) > .02 * max(cross_a, cross_b):
            return False
        if (a.ahash ^ b.ahash).bit_count() > threshold:
            return False
        # Hashes discard brightness and colour entirely. Retain modest exposure
        # changes, but reject unrelated flat images and recoloured artwork.
        mean_delta = a.mean - b.mean
        if abs(mean_delta) > 32:
            return False
        chroma_error = sum(abs(x-y) for x, y in zip(a.chroma, b.chroma)) / len(a.chroma)
        if chroma_error > 12:
            return False
        scale_a, scale_b = max(8., a.deviation), max(8., b.deviation)
        if max(scale_a, scale_b) > 2 * min(scale_a, scale_b):
            return False
        shape_error = math.sqrt(sum(
            ((x-a.mean)/scale_a - (y-b.mean)/scale_b)**2
            for x, y in zip(a.luma, b.luma)) / len(a.luma))
        if shape_error > .18 + min(threshold, 24) * .0075:
            return False
    return True


def structure_similarity(first, second):
    """A descriptive hash score, not a probability that deletion is safe."""
    if len(first.frames) != len(second.frames):
        return 0.
    distance = max((a.ahash ^ b.ahash).bit_count() for a, b in zip(first.frames, second.frames))
    return 100. * (1. - distance / 256.)
