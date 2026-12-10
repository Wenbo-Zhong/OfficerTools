"""Copy a decoded frame before applying display orientation."""
from PIL import ImageOps


def read_frame(source, index):
    source.seek(index)
    # Pillow can retain the preceding palette across TIFF IFDs. Clear it
    # before decoding a non-palette frame, preserving real palette frames.
    if source.format == "TIFF" and source.mode not in ("P", "PA"):
        source.palette = None
    return source.copy()


def displayed_frame(source, index):
    # Applying EXIF to an independent copy avoids reloading Pillow's shared
    # TIFF decoder with the previous frame's mode.
    return ImageOps.exif_transpose(read_frame(source, index))
