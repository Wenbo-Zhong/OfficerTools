"""Capture operations."""
from __future__ import annotations

from officertools.engine.common import Job, Result


def parse_bbox(raw):
    values=[int(v.strip()) for v in raw.split(",")]
    if len(values)!=4 or values[2]<=0 or values[3]<=0:
        raise RuntimeError("区域格式：左,上,宽,高；宽高需大于零。")
    return values


def screenshot(job: Job) -> Result:
    from PIL import ImageGrab

    try:
        if job.opt("bbox"):
            x,y,w,h=parse_bbox(job.opt("bbox"))
            im=ImageGrab.grab(bbox=(x,y,x+w,y+h),all_screens=True)
        else:
            im = ImageGrab.grab(all_screens=True)
    except TypeError:
        im = ImageGrab.grab()
    dest = job.outdir / "screenshot.png"
    im.save(dest, format="PNG")
    return Result("已截取 {}×{} 像素。".format(im.width, im.height), [dest])
