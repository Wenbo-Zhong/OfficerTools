"""Editable disjoint regions for bounded normal RGB path groups."""
import math
from dataclasses import dataclass, replace

import fitz
import pyclipper

from .pdf_path_geometry import converted, filled, integers, polygon_path
from .pdf_shapes import path_commands


@dataclass
class Region:
    polygons: list
    color: tuple
    alpha: float
    pixel: tuple = None


class Budget:
    def __init__(self, plain_blend=None):
        self.operations = 0
        self.plain_blend = plain_blend

    def checked(self, regions):
        if len(regions) > 256 or sum(len(p) for r in regions for p in r.polygons) > 65536:
            raise ValueError("PDF group region limit")
        return regions

    def boolean(self, first, second, operation):
        self.operations += 1
        if self.operations > 8192:
            raise ValueError("PDF group operation limit")
        if not first:
            return []
        if not second:
            return first if operation == pyclipper.CT_DIFFERENCE else []
        clipper = pyclipper.Pyclipper()
        clipper.AddPaths(first, pyclipper.PT_SUBJECT, True)
        clipper.AddPaths(second, pyclipper.PT_CLIP, True)
        return clipper.Execute(operation, pyclipper.PFT_NONZERO, pyclipper.PFT_NONZERO)

    def over(self, backdrop, source, blend=None):
        """Partition geometry before normal source-over color/alpha blending."""
        if source.alpha == 0 or not source.polygons:
            return backdrop
        blend = blend or self.plain_blend
        result, remaining = [], source.polygons
        for old in backdrop:
            overlap = self.boolean(old.polygons, source.polygons, pyclipper.CT_INTERSECTION)
            outside = self.boolean(old.polygons, source.polygons, pyclipper.CT_DIFFERENCE)
            if outside:
                result.append(replace(old, polygons=outside))
            if overlap:
                alpha = source.alpha+old.alpha*(1-source.alpha)
                pixel = None
                if blend is None:
                    color = tuple((a*source.alpha+b*old.alpha*(1-source.alpha))/alpha
                                  for a, b in zip(source.color, old.color))
                else:
                    color, alpha, pixel = blend(source, old)
                result.append(Region(overlap, color, alpha, pixel))
            remaining = self.boolean(remaining, old.polygons, pyclipper.CT_DIFFERENCE)
            self.checked(result)
        if remaining:
            result.append(replace(source, polygons=remaining))
        return self.checked(result)

    def knockout(self, backdrop, source, retain_boundaries=False):
        """A later paint replaces the earlier contribution under its shape."""
        result, remaining = [], source.polygons
        for old in backdrop:
            outside = self.boolean(old.polygons, source.polygons, pyclipper.CT_DIFFERENCE)
            if outside:
                result.append(replace(old, polygons=outside))
            if retain_boundaries:
                overlap = self.boolean(old.polygons, source.polygons, pyclipper.CT_INTERSECTION)
                if overlap:
                    result.append(replace(source, polygons=overlap))
                    remaining = self.boolean(remaining, old.polygons, pyclipper.CT_DIFFERENCE)
        if remaining:
            result.append(replace(source, polygons=remaining))
        return self.checked(result)


def editable_group_regions(page, *, blends=False, isolated_knockout=False, sample_knockout_colors=False,
                           backdrop_knockout=False, native_page_colors=False, multiply_fills=False):
    """Keep normal uniform paths as vectors after composing each group once.

    Called only after the source Form's colorspace/mask/blend rules passed.
    Gradients, text, images, unchecked knockout, device hairlines and large subdivisions
    keep their original appearance. Source geometry uses the existing .04 pt
    curve/outline and .001 pt polygon rules; no pixel buffer is allocated.
    """
    try:
        kind, space = page.parent.xref_get_key(page.xref, "Group/CS")
        if (kind != "null" and space != "/DeviceRGB"
                and not (native_page_colors and space in ("/DeviceGray", "/DeviceCMYK"))):
            return None
        drawings = page.get_drawings(extended=True)
        log = page.get_bboxlog()
        allowed = ("fill-path", "stroke-path", "fill-text", "ignore-text") if blends else (
            "fill-path", "stroke-path", "ignore-text")
        if len(drawings) > 1024 or any(kind not in allowed for kind, _ in log):
            return None
        paints = [path for path in drawings if path["type"] not in ("group", "clip")]
        if (len(paints) > 128 or
                sum(2 if path["type"] == "fs" else 1 for path in paints) !=
                sum(kind in ("fill-path", "stroke-path") for kind, _ in log)):
            return None
        budget = Budget(blends.function("Normal") if blends else None)
        frames = [dict(level=-1, alpha=1, regions=[], knockout=False, paints=0, blend=None)]
        clips = []
        bounds = page.rect
        page_clip = [integers([bounds.tl, bounds.tr, bounds.br, bounds.bl])]

        def close():
            frame = frames.pop()
            if frame["knockout"] == "wrapper" and frame["paints"] != 1:
                raise ValueError("Only the native single fill/stroke wrapper may knock out")
            regions = []
            for region in frame["regions"]:
                # For isolated knockout fills keep ca * group alpha at full
                # precision. The sampled RGBA bytes validate it downstream.
                if blends and frame["alpha"] != 1 and not multiply_fills:
                    color, alpha, pixel = blends.group_alpha(region, frame["alpha"])
                    region = replace(region, color=color, alpha=alpha, pixel=pixel)
                else:
                    region = replace(region, alpha=region.alpha*frame["alpha"],
                                     pixel=region.pixel if frame["alpha"] == 1 else None)
                if region.alpha > 0:
                    regions.append(region)
            if not frames[-1]["regions"]:
                # Regions are already disjoint. An empty parent needs only
                # their group alpha, not another quadratic partition pass.
                frames[-1]["regions"] = budget.checked(regions)
                return
            for region in regions:
                # Whole-page native sampling needs the real paint partition;
                # blending here only supplies provisional color and alpha.
                frames[-1]["regions"] = budget.over(
                    frames[-1]["regions"], region, frame["blend"])

        for index, path in enumerate(drawings):
            level = path.get("level", 0)
            while len(frames) > 1 and frames[-1]["level"] >= level:
                close()
            clips = [(depth, clip) for depth, clip in clips if depth < level]
            if path["type"] == "group":
                alpha = float(path.get("opacity", 1))
                knockout = bool(path.get("knockout", False))
                mode = path.get("blendmode", "Normal")
                blend = None
                if mode != "Normal":
                    if not blends:
                        return None
                    blend = blends.function(mode)
                    if blend is None:
                        return None
                if not math.isfinite(alpha) or not 0 <= alpha <= 1 or len(frames) > 32:
                    return None
                # The isolated Form starts with a transparent backdrop. MuPDF
                # also emits a non-isolated wrapper for a single fill+stroke.
                if frames[-1]["knockout"]:
                    # MuPDF wraps a Multiply fill in a synthetic group. The
                    # source check excludes real child Forms. Keep this one
                    # fill in the knockout frame so its footprint replaces
                    # siblings, then sample each disjoint region on the Form.
                    if (multiply_fills and sample_knockout_colors
                            and frames[-1]["knockout"] == "isolated"
                            and not knockout and not path.get("isolated", True)
                            and mode == "Multiply" and alpha == 1
                            and index+1 < len(drawings)
                            and drawings[index+1]["type"] == "f"
                            and drawings[index+1]["level"] == level+1
                            and (index+2 == len(drawings) or drawings[index+2]["level"] <= level)):
                        continue
                    return None
                if knockout:
                    # A group blend applies to the completed group, not to
                    # its siblings. Use its real backdrop for the final color.
                    if mode != "Normal" and not sample_knockout_colors:
                        return None
                    if path.get("isolated", True):
                        if not isolated_knockout:
                            return None
                        knockout = "isolated"
                    elif backdrop_knockout:
                        # A compositor-generated combined fill/stroke wrapper
                        # also enters here; it is dealt with as one paint below.
                        knockout = "backdrop"
                    elif alpha == 1:
                        knockout = "wrapper"
                    else:
                        return None
                frames.append(dict(level=level, alpha=alpha, regions=[], knockout=knockout,
                                   paints=0, blend=blend))
            elif path["type"] == "clip":
                clips.append((level, filled(path_commands(path), path.get("even_odd", False))))
            else:
                if path["type"] not in ("f", "s", "fs"):
                    return None
                frame = frames[-1]
                frame["paints"] += 1
                if (frame["knockout"] == "wrapper" and (path["type"] != "fs" or frame["paints"] != 1)
                        or frame["knockout"] == "isolated" and path["type"] == "fs"):
                    return None
                active = [page_clip, *[clip for _, clip in clips]]
                for item in converted(path, path_commands(path), active):
                    color, alpha = tuple(item["fill"]), float(item["fill_opacity"])
                    if (len(color) != 3 or not all(math.isfinite(v) and 0 <= v <= 1 for v in color)
                            or not math.isfinite(alpha) or not 0 <= alpha <= 1):
                        return None
                    region = Region(filled(path_commands(item)), color, alpha)
                    budget.checked([region])
                    # MuPDF skips zero-opacity source paths in an isolated PDF
                    # knockout group. Keep the earlier paint under that path.
                    if frame["knockout"] in ("isolated", "backdrop") and alpha == 0:
                        continue
                    if frame["knockout"]:
                        frame["regions"] = budget.knockout(
                            frame["regions"], region,
                            sample_knockout_colors and frame["knockout"] in ("isolated", "backdrop"))
                    else:
                        frame["regions"] = budget.over(frame["regions"], region)
        while len(frames) > 1:
            close()
        return [polygon_path(region.polygons, {"seqno": 0}, region.color, region.alpha)
                for region in frames[0]["regions"]]
    except (ValueError, KeyError, TypeError, IndexError, OverflowError, pyclipper.ClipperException):
        return None
