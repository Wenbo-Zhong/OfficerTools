"""Independent crop recognition and complete ordered ink confirmation."""
import csv
import hashlib
import io
import json
import unicodedata
from pathlib import Path

from PIL import ImageOps

from ..common import checkpoint, run_cmd
from .ink import _components, _ink


def _confirmation_detector(detector):
    """Use the selected detector's bundled companion models, never system data."""
    executable, original_options = detector
    if "--tessdata-dir" not in original_options:
        return None
    options = list(original_options)
    data_index = options.index("--tessdata-dir")+1
    root = Path(options[data_index]).parent / "confirmation"
    manifest = root / "MODELS.json"
    if not manifest.is_file():
        return None
    try:
        metadata = json.loads(manifest.read_text("utf-8"))
        languages = options[options.index("-l")+1].split("+")
        models = metadata["models"]
        for language in languages:
            path = root / (language+".traineddata")
            item = models[language]
            if (path.stat().st_size != item["bytes"]
                    or hashlib.sha256(path.read_bytes()).hexdigest() != item["sha256"]):
                return None
        if not isinstance(metadata["version"], str) or not metadata["version"]:
            return None
    except (OSError, ValueError, KeyError, TypeError):
        return None
    options[data_index] = str(root)
    return (executable, options), metadata["version"]


def _alternate_partition(image, expected, companion, workspace):
    if companion is None:
        return None
    detector, version = companion
    result = _confirmed_partition(image, expected, detector, workspace)
    if result is not None:
        for record in result:
            record["confirmation_model"] = version
    return result


def _crop_recognition(gray, box, detector, workspace, mode, languages=None, padding=None):
    executable, original_options = detector
    options = list(original_options)
    if languages:
        options[options.index("-l")+1] = languages
    options[options.index("--psm")+1] = str(mode)
    path, base = workspace/"glyph.png", workspace/"glyph"
    pad = max(8, round(gray.height*.3)) if padding is None else padding
    ImageOps.expand(gray.crop(box), pad, 255).save(path)
    checkpoint()
    run_cmd([executable, str(path), str(base)]+options+["--dpi", "300", "tsv"])
    rows = csv.DictReader(io.StringIO(base.with_suffix(".tsv").read_text("utf-8")), delimiter="\t")
    words = [row for row in rows if row.get("level") == "5" and row.get("text", "").strip()]
    return {"detected": "".join(row["text"].strip() for row in words),
            "confidence": min((float(row["conf"]) for row in words), default=-1)}


def _confirm_components(gray, runs, expected, detector, workspace, languages, context_length=3,
                        modes=(7, 13), padding_options=(None,)):
    """Confirm a one-component-per-character assignment without splitting ink."""
    if len(runs) != len(expected):
        return None

    def comparable(text):
        return unicodedata.normalize("NFKC", text).casefold()

    verification = [_crop_recognition(gray, box, detector, workspace, 10, languages) for box in runs]
    independent = [result["confidence"] >= 50 and comparable(result["detected"]) == comparable(char)
                   for result, char in zip(verification, expected)]
    confirmed, cache = list(independent), {}
    for index, valid in enumerate(independent):
        if valid:
            continue
        for count in range(2, context_length+1):
            for first in range(max(0, index-count+1), min(index+1, len(runs)-count+1)):
                last = first+count
                anchors = [n for n in range(first, last) if independent[n]]
                if not anchors:
                    continue
                boxes = runs[first:last]
                box = (boxes[0][0], min(b[1] for b in boxes), boxes[-1][2], max(b[3] for b in boxes))
                for mode in modes:
                    for padding in padding_options:
                        key = first, last, mode, padding
                        if key not in cache:
                            arguments = {} if padding is None else {"padding": padding}
                            cache[key] = _crop_recognition(
                                gray, box, detector, workspace, mode, languages, **arguments)
                        result = cache[key]
                        if result["confidence"] >= 80 and comparable(result["detected"]) == comparable(expected[first:last]):
                            verification[index] = dict(result, context=expected[first:last],
                                                       anchor="".join(expected[n] for n in anchors), mode=mode)
                            if padding is not None:
                                verification[index]["padding"] = padding
                            confirmed[index] = True
                            break
                    if confirmed[index]:
                        break
                if confirmed[index]:
                    break
            if confirmed[index]:
                break
    return [dict(result, box=box) for result, box in zip(verification, runs)] if all(confirmed) else None


def _confirmed_partition(image, expected, detector, workspace):
    executable, original_options = detector
    options = list(original_options)
    language_index = options.index("-l")+1
    languages = [name for name in options[language_index].split("+")
                 if name.startswith(("chi_", "jpn", "kor"))]
    if not languages:
        return None
    # English fallback frequently calls isolated 具 "A" or 混 "Et".
    # Use only the already selected CJK models, without a character whitelist.
    options[language_index] = "+".join(languages)
    options[options.index("--psm")+1] = "10"
    gray, mask = _ink(image)
    runs = _components(mask)
    if not runs or len(runs) < len(expected) or len(runs) > 6*len(expected):
        return None
    if len(runs) == len(expected):
        # One extra glyph supplies context for short CJK number phrases.
        # The fixed border retry changes only white padding, keeping every
        # observed ink group and the existing independent-anchor threshold.
        return _confirm_components(gray, runs, expected, detector, workspace, "+".join(languages),
                                   context_length=4, padding_options=(None, 16))
    cache = {}

    def recognize(first, last):
        checkpoint()
        key = first, last
        if key not in cache:
            boxes = runs[first:last]
            box = [boxes[0][0], min(b[1] for b in boxes),
                   boxes[-1][2], max(b[3] for b in boxes)]
            # A broad group is not a single CJK character. Thin individual
            # strokes remain eligible; recognition must confirm their identity.
            if box[2]-box[0] > image.height*1.6:
                cache[key] = None
                return None
            result = _crop_recognition(gray, box, (executable, options), workspace, 10)
            cache[key] = (dict(result, box=box)
                          if len(result["detected"]) == 1 and result["confidence"] >= 50 else None)
        return cache[key]

    # Require one complete, unambiguous ordered partition. Disconnected
    # radicals are merged only when the resulting crop is recognized as the
    # expected glyph. This also prevents a repeated glyph shifting by one slot.
    states, contexts = {0: [[]]}, {}
    for index, char in enumerate(expected):
        following = {}
        remaining = len(expected)-index-1
        for first, paths in states.items():
            for last in range(first+1, min(first+6, len(runs)-remaining)+1):
                candidate = recognize(first, last)
                for path in paths:
                    verified = candidate if candidate is not None and candidate["detected"] == char else None
                    # A detached mark or a CJK glyph can need the preceding
                    # confirmed glyph's context. Keep its own complete ink
                    # group and require an exact anchored recognition.
                    # Keep the full ordered-partition ambiguity check below.
                    if verified is None and path:
                        boxes = runs[first:last]
                        box = [boxes[0][0], min(b[1] for b in boxes), boxes[-1][2], max(b[3] for b in boxes)]
                        anchor = path[-1]["box"]
                        context_box = [anchor[0], min(anchor[1], box[1]), box[2], max(anchor[3], box[3])]
                        for mode in (7, 13):
                            key = tuple(context_box), mode
                            if key not in contexts:
                                contexts[key] = _crop_recognition(gray, context_box, (executable, options), workspace, mode)
                            evidence = contexts[key]
                            expected_context = expected[index-1:index+1]
                            if (evidence["confidence"] >= 80
                                    and unicodedata.normalize("NFKC", evidence["detected"])
                                    == unicodedata.normalize("NFKC", expected_context)):
                                verified = dict(evidence, box=box, context=expected_context,
                                                anchor=expected[index-1], mode=mode)
                                break
                    if verified is not None:
                        entries = following.setdefault(last, [])
                        entries.append(path+[verified])
                        del entries[2:]  # Two paths already establish ambiguity.
        states = following
        if not states:
            return None
    paths = states.get(len(runs), [])
    return paths[0] if len(paths) == 1 else None
