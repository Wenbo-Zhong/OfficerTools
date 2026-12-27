"""Verified black underpainting and internal erasures in luminosity masks."""
import pyclipper

from .pdf_group_composite import Budget


def black_mask_regions(paints):
    """Partition in paint order. Pure black reduces luminance, not group alpha."""
    budget = Budget()
    base = paints[0] if paints[0].color == (0,) else None
    if base is not None and base.alpha != 1:
        return None
    regions = []
    for index, paint in enumerate(paints):
        if index and paint.color == (0,):
            # Check actual current support, including holes, cuts made by
            # earlier erasures and any areas restored by intervening fills.
            support = [polygon for region in regions if region.color[0] > 0 and region.alpha > 0
                       for polygon in region.polygons]
            if budget.boolean(paint.polygons, support, pyclipper.CT_DIFFERENCE):
                return None
        elif index and base is not None:
            if budget.boolean(paint.polygons, base.polygons, pyclipper.CT_DIFFERENCE):
                return None
        regions = budget.over(regions, paint)
    return regions
