"""Independent crop recognition and complete ordered ink confirmation."""
import hashlib
import json
import unicodedata
from pathlib import Path

from ..common import checkpoint
from .crops import _crop_recognition, _crop_recognitions
from .ink import _components, _ink


def _model_matches(path, item):
    return (path.stat().st_size == item["bytes"]
            and hashlib.sha256(path.read_bytes()).hexdigest() == item["sha256"])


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
            if not _model_matches(path, item):
                return None
        if not isinstance(metadata["version"], str) or not metadata["version"]:
            return None
    except (OSError, ValueError, KeyError, TypeError):
        return None
    options[data_index] = str(root)
    return (executable, options), metadata["version"]


def _gap_confirmation_candidates(detector):
    """Return independently pinned pairs for exact CJK gap crops only."""
    executable, original_options = detector
    if "--tessdata-dir" not in original_options or "-l" not in original_options:
        return []
    options = list(original_options)
    data_index, language_index = options.index("--tessdata-dir")+1, options.index("-l")+1
    result = []
    try:
        primary_root = Path(options[data_index])
        metadata = json.loads((primary_root.parent / "confirmation/MODELS.json").read_text("utf-8"))
        selected = options[language_index].split("+")
        version = metadata["primary_version"]
        if not isinstance(version, str) or not version:
            return []
        for item in metadata["gap_candidates"]:
            language = item["language"]
            if item["source"] not in selected:
                continue
            primary, secondary = metadata["primary_models"][language], metadata["models"][language]
            # Two copies of the same model do not provide independent evidence.
            if (primary["sha256"] == secondary["sha256"]
                    or not _model_matches(primary_root / (language+".traineddata"), primary)):
                continue
            alternate_options = list(options)
            alternate_options[language_index] = language
            alternate = executable, alternate_options
            companion = _confirmation_detector(alternate)
            if companion is not None:
                result.append((alternate, companion, version))
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return []
    return result


def _alternate_partition(image, expected, companion, workspace):
    if companion is None:
        return None
    detector, version = companion
    result = _confirmed_partition(image, expected, detector, workspace)
    if result is not None:
        for record in result:
            record["confirmation_model"] = version
    return result


def _confirm_components(gray, runs, expected, detector, workspace, languages, context_length=3,
                        modes=(7, 13), padding_options=(None,), partial=False):
    """Confirm a one-component-per-character assignment without splitting ink."""
    if len(runs) != len(expected):
        return None

    def comparable(text):
        return unicodedata.normalize("NFKC", text).casefold()

    verification = _crop_recognitions(gray, runs, detector, workspace, 10, languages)
    independent = [result["confidence"] >= 50 and comparable(result["detected"]) == comparable(char)
                   for result, char in zip(verification, expected)]
    confirmed, cache = list(independent), {}
    for index, valid in enumerate(independent):
        if valid:
            continue
        # Several suffixes can confirm the same isolated terminal mark.
        # Compare the anchored readings instead of keeping the first hit.
        best_suffix = partial and index == len(expected)-1 and expected[index] in ".,"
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
                        if (80 <= result["confidence"] <= 100
                                and comparable(result["detected"]) == comparable(expected[first:last])
                                and (not confirmed[index] or result["confidence"] > verification[index]["confidence"])):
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
            if confirmed[index] and not best_suffix:
                break
    if not partial and not all(confirmed):
        return None
    return [dict(result, box=box) if valid else None
            for result, box, valid in zip(verification, runs, confirmed)]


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
