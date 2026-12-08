"""Confirm complete punctuation ink without assigning neighboring strokes."""
import tempfile
from pathlib import Path

from PIL import Image

from .confirmation import _crop_recognition
from .ink import _components, _ink


def refine_symbols(image_path, report, characters, line_boxes, detector):
    """Confirm complete ASCII symbol ink within its measured line."""
    languages = detector[1][detector[1].index("-l")+1].split("+")
    languages = [name for name in languages if not name.startswith(("chi_", "jpn", "kor"))]
    if not languages:
        return
    with Image.open(image_path) as image, tempfile.TemporaryDirectory(prefix="ocr-symbol-") as temporary:
        workspace = Path(temporary).resolve()
        cached = {}
        for char in characters:
            text = char["detected"]
            if (len(text) != 1 or not text.isascii() or text.isalnum() or text.isspace()
                    or char.get("geometry_rejection") or char.get("reject_word_geometry")):
                continue
            line = tuple(report["matches"][char["word_index"]]["line"])
            region = line_boxes.get(line)
            if region is None:
                continue
            if line not in cached:
                gray, mask = _ink(image.crop(region))
                cached[line] = gray, _components(mask)
            gray, runs = cached[line]
            candidates = []
            raw = char["box"]
            for box in runs:
                absolute = [box[0]+region[0], box[1]+region[1],
                            box[2]+region[0], box[3]+region[1]]
                if min(absolute[2], raw[2]) <= max(absolute[0], raw[0]):
                    continue
                proof = _crop_recognition(gray, box, detector, workspace, 10, "+".join(languages))
                if proof["confidence"] >= 80 and proof["detected"] == text:
                    candidates.append(dict(proof, box=absolute))
            if len(candidates) != 1 or candidates[0]["box"] == raw:
                continue
            proof = candidates[0]
            char["original_box"] = raw
            char["box"] = proof["box"]
            char["coordinate_source"] = "image-ink-confirmed"
            char["geometry_verification"] = {key: value for key, value in proof.items() if key != "box"}
            char["geometry_verification"]["method"] = "complete-independent-symbol-ink"
