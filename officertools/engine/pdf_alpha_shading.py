"""Reduce a single axial color shading inside an Alpha mask to its support."""
from .pdf_group_composite import Budget, Region
from .pdf_path_geometry import filled
from .pdf_shapes import editable_paths, path_commands


def axial_alpha_fields(current, ops):
    """Use measured clipping and opacity; color samples do not affect Alpha."""
    count = sum(op in (b"sh", b"f", b"F", b"f*") for _, op in ops)
    if sum(op == b"sh" for _, op in ops) != 1 or not 1 <= count <= 32:
        return None
    # editable_paths includes the checked native shading footprint. It applies
    # the CTM, optional shading BBox, Extend flags and active clipping paths.
    paths = editable_paths(current, image_clips=True)
    if not paths or len(paths) != count or sum("gradient" in path for path in paths) != 1:
        return None
    budget, regions = Budget(), []
    for path in paths:
        if path.get("type") != "f" or not 0 < path["fill_opacity"] <= 1:
            return None
        contours = filled(path_commands(path), path.get("even_odd", False))
        if not contours:
            return None
        # All shapes contribute to the coverage union, including black.
        regions = budget.over(regions, Region(contours, (1.,), path["fill_opacity"]))
    # Keep the existing boundary density guard even for one clipped shading.
    return [(region.polygons, region.alpha) for region in regions], True
