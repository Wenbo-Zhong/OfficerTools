"""Review uncertain English lines without changing the primary OCR or its text layer."""
from collections import defaultdict
import csv
import io
import math
import re

from PIL import Image, ImageOps

from .common import Cancelled
from .ocr_extra_review import _models, _overlap
from .ocr_geometry.crops import _crop_recognitions


LIMIT = 16
LOW = 80


def _lines(tsv, size):
    lines = defaultdict(list)
    # Tesseract writes literal quotes, including a single opening quotation mark.
    for row in csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE):
        if row.get("level") != "5" or not (row.get("text") or "").strip():
            continue
        key = tuple(int(row[k]) for k in ("block_num", "par_num", "line_num"))
        x, y, w, h = (int(row[k]) for k in ("left", "top", "width", "height"))
        confidence = float(row["conf"])
        if (row.get("page_num") != "1" or min(key) < 1 or None in row
                or not (0 <= confidence <= 100 and 0 <= x < x+w <= size[0] and 0 <= y < y+h <= size[1])):
            raise ValueError("Invalid word record")
        lines[key].append(dict(text=row["text"], confidence=confidence, box=[x, y, x+w, y+h]))
    result = []
    for key, words in lines.items():
        bounds = [op(w["box"][i] for w in words) for i, op in enumerate((min, min, max, max))]
        result.append(dict(line=list(key), box=bounds, words=words))
    return result


def _select(lines):
    pending, skipped = [], []
    for row in lines:
        words = row["words"]
        row["uncertain"] = [i for i, w in enumerate(words) if w["confidence"] < LOW]
        if not row["uncertain"]:
            continue
        box = row["box"]
        reason = None
        if not any(re.search("[a-zA-Z]", words[i]["text"]) for i in row["uncertain"]):
            reason = "no-english-candidate"
        elif any(any(c.isalpha() and not c.isascii() for c in w["text"]) for w in words):
            reason = "mixed-script"
        elif sum(w["confidence"] >= 85 and bool(re.search("[a-zA-Z]", w["text"])) for w in words) < 2:
            reason = "no-context"
        elif any(a["box"][2] > b["box"][0] or b["box"][0]-a["box"][2] > 8*(box[3]-box[1])
                 for a, b in zip(words, words[1:])):
            reason = "ambiguous-spacing"
        if reason:
            skipped.append(dict(row, reason=reason))
        else:
            pending.append(row)
    selected = []
    pending.sort(key=lambda row: min(w["confidence"] for w in row["words"]))
    for row in pending:
        if len(selected) >= LIMIT:
            skipped.append(dict(row, reason="page-limit"))
        elif any(other is not row and _overlap(other["box"], row["box"]) for other in lines):
            skipped.append(dict(row, reason="overlapping-line"))
        else:
            selected.append(row)
    return selected, skipped


def _single_edit(a, b):
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) == 1
    if len(a) < len(b):
        a, b = b, a
    if len(a) != len(b)+1:
        return False
    pos = next((i for i, pair in enumerate(zip(a, b)) if pair[0] != pair[1]), len(b))
    return a[pos+1:] == b[pos:]


def _propose(row, offsets):
    """Only the separate draft can change, with an unambiguous line and three equal reads."""
    raw = [w["text"] for w in row["words"]]
    answer = row["qwen"].splitlines()
    if len(answer) != 1 or len(answer[0].split()) != len(raw):
        return "different-layout"
    proposed = answer[0].split()
    diff = [i for i, (a, b) in enumerate(zip(raw, proposed)) if a != b]
    if not diff:
        return "agreed"
    if len(diff) != 1 or diff[0] not in row["uncertain"]:
        return "context-disagrees"
    i = diff[0]
    old, new = raw[i], proposed[i]
    if (not re.fullmatch(r"[A-Za-z][A-Za-z'.,_-]{1,47}", old)
            or not re.fullmatch(r"[A-Za-z][A-Za-z'.,-]{1,47}", new)
            or not _single_edit(old, new)):
        return "uncertain-edit"
    votes = row["words"][i].get("crops", [])
    if len(votes) != 2 or not all(v["detected"] == new and 85 <= v["confidence"] <= 100 for v in votes):
        return "unconfirmed"
    matches = offsets.get(tuple(raw), [])
    if len(matches) != 1:
        return "ambiguous-text"
    start = matches[0][i]
    row["change"] = dict(original=old, replacement=new, text_start=start, text_end=start+len(old),
                         word_index=i)
    return "draft-only"


def _text_offsets(text):
    result = defaultdict(list)
    start = 0
    for line in text.splitlines(keepends=True):
        tokens = list(re.finditer(r"\S+", line))
        result[tuple(m.group() for m in tokens)].append([start+m.start() for m in tokens])
        start += len(line)
    return result


class EnglishReview:
    """Lazily start at most one local recognizer for the whole batch."""

    def __init__(self, job, stack, detector):
        self.job = job
        self.stack = stack
        self.detector = detector
        self.recognizer = None
        self.disabled = False

    def page(self, path, base, original, tsv):
        from .vlm import Recognizer

        report = dict(mode="english-review", minimum_crop_confidence=85, below=LOW, limit=LIMIT,
                      lines=[], skipped=[], changes=[], original=original)
        with Image.open(path) as source:
            try:
                lines = _lines(tsv, source.size)
            except (ValueError, KeyError, TypeError, csv.Error):
                report["reason"] = "invalid-layout"
                return original, report
            selected, report["skipped"] = _select(lines)
            if not selected:
                report["reason"] = "no-safe-line"
                return original, report
            image = source.convert("RGB")
        offsets = _text_offsets(original)
        for index, row in enumerate(selected):
            if self.disabled:
                report["skipped"].append(dict(row, reason="qwen-unavailable"))
                continue
            self.job.checkpoint(self.job.progress_value, f"Qwen 复核英文低分行 {index+1} / {len(selected)}")
            crop = image.crop(row["box"])
            factor = min(2, 1500/crop.width, 64/crop.height)
            if factor > 1:
                crop = crop.resize(tuple(round(v*factor) for v in crop.size), Image.Resampling.LANCZOS)
            patch = base.with_name(base.name+"-check.png")
            ImageOps.expand(crop, 16, "white").save(patch)
            try:
                if self.recognizer is None:
                    self.recognizer = self.stack.enter_context(Recognizer(self.job))
                row["qwen"] = self.recognizer.transcribe(patch, "eng")
            except Cancelled:
                raise
            except (RuntimeError, OSError):
                # A local runtime error can contain a command or an API key.
                self.disabled = True
                report["skipped"].append(dict(row, reason="qwen-unavailable"))
                continue
            self.job.checkpoint()
            report["lines"].append(row)
        changed = [row["words"][i] for row in report["lines"] for i in row["uncertain"]
                   if row["qwen"].split() != [w["text"] for w in row["words"]]]
        models = _models(self.detector) if changed else None
        if models:
            gray = image.convert("L")
            try:
                for detector in models[0]:
                    self.job.checkpoint()
                    votes = _crop_recognitions(gray, [w["box"] for w in changed], detector, base.parent, 7,
                                               padding=10)
                    for word, vote in zip(changed, votes, strict=True):
                        if math.isfinite(vote["confidence"]):
                            word.setdefault("crops", []).append(vote)
            except Cancelled:
                raise
            except (OSError, RuntimeError, ValueError):
                report["reason"] = "crop-failed"
                for word in changed:
                    word.pop("crops", None)
        elif changed:
            report["reason"] = "no-companion"
        edits = []
        for row in report["lines"]:
            row["decision"] = _propose(row, offsets)
            if "change" in row:
                edits.append(row["change"])
        # A repeated detector row must not rewrite the same span twice.
        draft = original
        used = set()
        for edit in sorted(edits, key=lambda e: -e["text_start"]):
            start, end = edit["text_start"], edit["text_end"]
            if start in used:
                report["reason"] = "duplicate-span"
                return original, report
            used.add(start)
            draft = draft[:start]+edit["replacement"]+draft[end:]
        report["changes"] = edits
        return draft, report
