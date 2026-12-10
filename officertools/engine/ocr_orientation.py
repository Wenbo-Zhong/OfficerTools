"""Optional lossless page orientation before transcription and positioning."""
from PIL import Image

from .pdf.analysis import detect_orientation
from .scan_preprocess import visible_image


def prepare(job, path, destination, label):
    with Image.open(path) as original:
        image = visible_image(original)
    angle, message = detect_orientation(image, job)
    original_size = image.size
    if angle:
        job.checkpoint()
        # OSD returns whole quarter turns. Pillow permutes these pixels exactly,
        # including 180/270 degrees outside the small-angle scan kernel.
        image = image.rotate(angle, expand=True)
        image.save(destination, dpi=(300, 300))
        path = destination
    report = {
        "source": label,
        "rotation_degrees_counterclockwise": angle,
        "original_size": original_size,
        "processed_size": image.size,
        "coordinate_space": "processed-image",
        "message": message,
        "notice": "OCR 输出和坐标使用校正后的图像；原文件保留。",
    }
    return path, report
