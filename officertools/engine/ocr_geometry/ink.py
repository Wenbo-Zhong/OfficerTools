"""Measured foreground masks, projection groups and fragment boundaries."""
from PIL import ImageOps


def cjk(char):
    point = ord(char)
    return (0x3400 <= point <= 0x9fff or 0xf900 <= point <= 0xfaff
            or 0x20000 <= point <= 0x323af)


def _ink(image):
    """Otsu mask with foreground polarity inferred from the crop boundary."""
    gray = image.convert("L")
    boundary = list(gray.crop((0, 0, gray.width, 1)).getdata())
    boundary += list(gray.crop((0, gray.height-1, gray.width, gray.height)).getdata())
    boundary.sort()
    if boundary and boundary[len(boundary)//2] < 128:
        gray = ImageOps.invert(gray)
    hist = gray.histogram()
    total = sum(hist)
    moment = sum(i*n for i, n in enumerate(hist))
    weight, first, best, cutoff = 0, 0, -1, 127
    for i, n in enumerate(hist):
        weight += n
        first += i*n
        if not weight or weight == total:
            continue
        score = (first/weight-(moment-first)/(total-weight))**2*weight*(total-weight)
        if score > best:
            best, cutoff = score, i
    return gray, gray.point(lambda value: 255 if value <= cutoff else 0)


def _components(mask):
    """Projection runs can be glyphs or glyph parts; never equal-width cells."""
    runs, start = [], None
    for x in range(mask.width+1):
        present = x < mask.width and mask.crop((x, 0, x+1, mask.height)).getbbox()
        if present and start is None:
            start = x
        elif not present and start is not None:
            bbox = mask.crop((start, 0, x, mask.height)).getbbox()
            runs.append((start, bbox[1], x, bbox[3]))
            start = None
    return runs


def _bounded_region(image, region, selected, boundaries):
    """Clip a fragment away from other measured words at verified blank edges."""
    region = list(region)
    start = min(box[0] for box in selected)
    end = max(box[2] for box in selected)
    for box in boundaries:
        if box[2] <= start:
            region[0] = max(region[0], box[2])
        elif box[0] >= end:
            region[2] = min(region[2], box[0])
    if region[0] >= region[2] or region[1] >= region[3]:
        return region
    _, mask = _ink(image.crop(region))
    mask_left = region[0]
    selected = {tuple(box) for box in selected}
    first_end = min(box[2] for box in selected)
    last_start = max(box[0] for box in selected)
    for box in boundaries:
        if tuple(box) in selected:
            continue
        if last_start <= box[0] < end and region[0] < box[0] < region[2]:
            column = box[0]-mask_left-1
            if not mask.crop((column, 0, column+1, mask.height)).getbbox():
                region[2] = box[0]
        elif start < box[2] <= first_end and region[0] < box[2] < region[2]:
            column = box[2]-mask_left
            if not mask.crop((column, 0, column+1, mask.height)).getbbox():
                region[0] = box[2]
    return region
