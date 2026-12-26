"""Verify overlapping Latin rectangles without cutting any connected stroke."""
from PIL import Image, ImageOps

from .crops import _crop_recognition


def _isolated_masks(mask, boxes):
    """Consume complete 8-connected islands in strict left-to-right order."""
    remaining = ImageOps.expand(mask, 1)
    pixels = remaining.load()
    parts = []
    for left, top, right, bottom in boxes:
        seed = next((y for y in range(top+1, bottom+1) if pixels[left+1, y]), None)
        if seed is None:
            return None
        part = Image.new("L", (right-left, bottom-top))
        stack = [(left+1, seed)]
        pixels[left+1, seed] = 0
        while stack:
            x, y = stack.pop()
            if not (left < x <= right and top < y <= bottom):
                return None  # A stroke continues outside its proposed rectangle.
            part.putpixel((x-left-1, y-top-1), 255)
            for a in range(x-1, x+2):
                for b in range(y-1, y+2):
                    if pixels[a, b]:
                        stack.append((a, b))
                        pixels[a, b] = 0
        if part.getbbox() != (0, 0, part.width, part.height):
            return None
        parts.append(part)
    return None if remaining.getbbox() else parts


def confirm_detached(gray, mask, runs, chars, region, detector, workspace, languages):
    """Only validate measured, unambiguous letters with independent crop evidence."""
    # Bound both flood-fill storage and the number of extra OCR requests.
    # Larger words retain the existing projection path.
    if len(chars) > 64 or mask.width*mask.height > 512*512:
        return None
    text = "".join(c["detected"] for c in chars)
    if not text.isascii() or not text.isalpha() or text != "".join(c["text"] for c in chars):
        return None
    x, y = region[:2]
    boxes = [(a-x, b-y, c-x, d-y) for a, b, c, d in (char["box"] for char in chars)]
    if (not all(0 <= a < c <= mask.width and 0 <= b < d <= mask.height for a, b, c, d in boxes)
            or sum((c-a)*(d-b) for a, b, c, d in boxes) > 512*512
            or any(a[0] >= b[0] or a[2] >= b[2] for a, b in zip(boxes, boxes[1:]))):
        return None
    parts = _isolated_masks(mask, boxes)
    if parts is None:
        return None

    verified, index = [], 0
    for run in runs:
        first = index
        while index < len(boxes) and boxes[index][2] <= run[2]:
            index += 1
        group = range(first, index)
        if len(group) < 2:
            continue
        if len(group) > 3:
            return None
        token = "".join(text[i] for i in group)
        together = _crop_recognition(gray, run, detector, workspace, 7, languages)
        if not 80 <= together["confidence"] <= 100 or together["detected"] != token:
            return None
        for i in group:
            isolated = Image.new("L", parts[i].size, 255)
            isolated.paste(gray.crop(boxes[i]), mask=parts[i])
            result = _crop_recognition(isolated, (0, 0, isolated.width, isolated.height),
                                       detector, workspace, 10, languages)
            if not 80 <= result["confidence"] <= 100 or result["detected"].casefold() != text[i].casefold():
                return None
            verified.append((chars[i], dict(result, box=boxes[i], method="isolated-8-connected-ink",
                                             group=token, group_confidence=together["confidence"])))
    return verified
