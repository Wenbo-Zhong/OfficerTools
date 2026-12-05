"""Compare decoded watermark assets, including resized/recompressed copies."""
import math
from PIL import Image, ImageChops, ImageStat


def similarity(first, second):
    a, b = first.convert("RGBA"), second.convert("RGBA")
    if a.size == b.size and a.tobytes() == b.tobytes():
        return 100.
    ratio_a, ratio_b = a.width/a.height, b.width/b.height
    if abs(ratio_a-ratio_b)/max(ratio_a, ratio_b) > .02:
        return 0.
    # Normalized resolution compares the complete asset, not only its hash.
    size = (128, max(8, min(512, round(128/ratio_a))))
    a, b = (item.resize(size, Image.Resampling.LANCZOS) for item in (a, b))
    def composite(image):
        white = Image.new("RGBA", image.size, "white")
        return Image.alpha_composite(white, image).convert("RGB")
    aa, bb = composite(a), composite(b)
    difference = ImageStat.Stat(ImageChops.difference(aa, bb))
    rms = math.sqrt(sum(value*value for value in difference.rms)/3)
    spread = max(16., *(ImageStat.Stat(image).stddev[channel] for image in (aa, bb) for channel in range(3)))
    alpha_error = ImageStat.Stat(ImageChops.difference(a.getchannel("A"), b.getchannel("A"))).rms[0]/255
    return max(0., 100*(1-max(rms/(3*spread), alpha_error)))
