"""Check source PDF groups before retaining native paints or visible regions."""
import math

import fitz
from pypdf.generic import ContentStream


UNIFORM_COLOR_SPACES = ("/DeviceRGB", "/DeviceGray", "/DeviceCMYK")
DEFAULT_COLOR_SPACES = ("/DefaultRGB", "/DefaultGray", "/DefaultCMYK")


def _boolean(value):
    return bool(getattr(value, "value", value))


def _normal(state):
    blend = state.get("/BM", "/Normal")
    if isinstance(blend, list):
        blend = blend[0] if blend else "/Normal"
    return (blend in ("/Normal", "/Compatible")
            and state.get("/SMask", "/None") == "/None"
            and not _boolean(state.get("/AIS")))


def splittable_group(form, resources, reader, inherited, depth=0, allow_alpha=False):
    """Keep source-over paints only when the group adds no extra operation.

    Internal alpha belongs to each paint. Group alpha, knockout and a different
    blending colorspace cannot be distributed across overlapping native shapes.
    """
    if depth > 32:
        raise ValueError("PDF Form nesting exceeds 32")
    group = form.get("/Group")
    if group:
        group = group.get_object()
        if (group.get("/S") != "/Transparency" or _boolean(group.get("/K"))
                or str(group.get("/CS", "/DeviceRGB")) != "/DeviceRGB"
                or not _normal(inherited)):
            return False
        if any(not math.isfinite(float(inherited.get(key, 1)))
               or not 0 <= float(inherited.get(key, 1)) <= 1
               or not allow_alpha and float(inherited.get(key, 1)) != 1 for key in ("/ca", "/CA")):
            return False
    state, stack = dict(inherited), []
    for args, op in ContentStream(form, reader).operations:
        if op == b"q":
            stack.append(dict(state))
        elif op == b"Q":
            state = stack.pop()
        elif op == b"gs":
            gs = resources["/ExtGState"][args[0]].get_object()
            state.update({key: gs[key] for key in ("/BM", "/SMask", "/ca", "/CA", "/AIS")
                          if key in gs})
            if not _normal(state):
                return False
        elif allow_alpha and (op == b"Tr" and int(args[0]) >= 4
                              or op in (b"cs", b"CS") and str(args[0]) == "/Pattern"):
            return False
        elif op == b"Do":
            child = resources["/XObject"][args[0]].get_object()
            if child.get("/Subtype") == "/Form" and not splittable_group(
                    child, child.get("/Resources", resources), reader, state, depth+1, allow_alpha):
                return False
    return not stack


def _blended_fills(operations, resources, extended):
    """Accept one explicit solid RGB contour per knockout paint.

    Each sibling in an isolated knockout group sees transparent black. The
    native display list and premultiplied samples must confirm every piece.
    """
    from .pdf_blend import SUPPORTED_MODES

    mode, stack = "/Normal", []
    fills = (b"f", b"F", b"f*") if extended else (b"f",)
    vertices = paints = 0
    for index, (args, op) in enumerate(operations):
        if op in fills:
            # Poppler can retain part of the previous color when a Normal
            # paint knocks out a blended one. Only allow a Normal base.
            if mode == "/Normal" and (not extended or paints):
                return False
            paints += 1
        if vertices:
            # Nothing may change the state, add a second contour or start
            # another paint while constructing a single straight-sided path.
            if op == b"l" and vertices < 128:
                if len(args) != 2 or not all(math.isfinite(float(v)) for v in args):
                    return False
                vertices += 1
            elif vertices >= 3 and op == b"h" and index+1 < len(operations) and operations[index+1][1] in fills:
                continue
            elif vertices >= 3 and op in fills:
                vertices = 0
            else:
                return False
        elif op == b"q":
            stack.append(mode)
        elif op == b"Q":
            if not stack:
                return False
            mode = stack.pop()
        elif op == b"gs":
            gs = resources["/ExtGState"][args[0]].get_object()
            if any(key not in ("/Type", "/BM", "/ca", "/CA") for key in gs):
                return False
            mode = gs.get("/BM", mode)
            if (not isinstance(mode, str) or not mode.startswith("/")
                    or not (mode[1:] in SUPPORTED_MODES or extended and mode == "/Normal")
                    or not 0 < float(gs.get("/ca", 1)) <= 1):
                return False
        elif op == b"rg":
            if len(args) != 3 or not all(0 <= float(c) <= 1 for c in args):
                return False
        elif op == b"re":
            if (index == 0 or operations[index-1][1] != b"rg"
                    or index+1 == len(operations) or operations[index+1][1] not in fills):
                return False
        elif extended and op == b"m":
            if (index == 0 or operations[index-1][1] != b"rg"
                    or len(args) != 2 or not all(math.isfinite(float(v)) for v in args)):
                return False
            vertices = 1
        elif op in fills:
            if index == 0 or operations[index-1][1] != b"re":
                return False
        else:
            return False
    return not stack and not vertices


def compositable_group(form, resources, reader, inherited, depth=0, isolated=False,
                       allow_backdrop=False, used_modes=None, allow_knockout=False,
                       allow_backdrop_knockout=False, sample_inner_blends=False,
                       extended_knockout=False):
    """Compose uniform paths only when their backdrop is fully known.

    A plain Form inherits its parent's isolation. A transparency Form starts a
    new group, resets blend/paint alpha, and uses its own isolation flag. Mixed
    paints inside a non-isolated group need its external backdrop and cannot
    be converted independently. Nested isolated groups remain self-contained.
    """
    from .pdf_blend import SUPPORTED_MODES

    if depth > 32:
        raise ValueError("PDF Form nesting exceeds 32")

    def safe(state, allow_blend):
        blend = state.get("/BM", "/Normal")
        if isinstance(blend, list):
            blend = blend[0] if blend else "/Normal"
        return (blend in ("/Normal", "/Compatible") or
                allow_blend and str(blend).lstrip("/") in SUPPORTED_MODES) and (
            state.get("/SMask", "/None") == "/None" and not _boolean(state.get("/AIS"))
            and not any(_boolean(state.get(key)) for key in ("/OP", "/op"))
            and all(state.get(key, "/Identity") in ("/Identity", "/Default") for key in ("/TR", "/TR2"))
            and all(math.isfinite(float(state.get(key, 1))) and 0 <= float(
                state.get(key, 1)) <= 1 for key in ("/ca", "/CA")))

    state = dict(inherited)
    group = form.get("/Group")
    knockout = False
    if group:
        group = group.get_object()
        knockout = _boolean(group.get("/K"))
        # Gray/CMYK groups require the in-page native color check. Their
        # blending space cannot be replaced by independent RGB arithmetic.
        spaces = UNIFORM_COLOR_SPACES if allow_backdrop else ("/DeviceRGB",)
        if (group.get("/S") != "/Transparency"
                or knockout and (not allow_knockout or not (allow_backdrop or _normal(state))
                                 or not (_boolean(group.get("/I")) or allow_backdrop_knockout))
                or str(group.get("/CS", "/DeviceRGB")) not in spaces
                or not safe(state, allow_backdrop)):
            return False
        isolated = _boolean(group.get("/I"))
        state.update({"/BM": "/Normal", "/ca": 1, "/CA": 1})
    if not safe(state, isolated or allow_backdrop) or any(
            key in resources.get("/ColorSpace", {}) for key in DEFAULT_COLOR_SPACES):
        return False
    stack = []
    operations = ContentStream(form, reader).operations
    if len(operations) > 8192:
        return False
    # Only the isolated-object path samples this Form on transparent black.
    # Never opt in a nested Form or a group that depends on the page backdrop.
    blended_fills = (sample_inner_blends and allow_backdrop and knockout and isolated
                     and group.get("/CS") == "/DeviceRGB"
                     and inherited.get("/BM", "/Normal") == "/Normal"
                     and _blended_fills(operations, resources, extended_knockout))
    allowed = {b"q", b"Q", b"cm", b"w", b"J", b"j", b"M", b"d", b"ri", b"i",
               b"m", b"l", b"c", b"v", b"y", b"h", b"re", b"S", b"s", b"f", b"F",
               b"f*", b"B", b"B*", b"b", b"b*", b"n", b"W", b"W*", b"rg", b"RG",
               b"g", b"G", b"sc", b"SC"}
    for args, op in operations:
        if op == b"q":
            stack.append(dict(state))
        elif op == b"Q":
            state = stack.pop()
        elif op == b"gs":
            values = resources["/ExtGState"][args[0]].get_object()
            state.update({key: values[key] for key in (
                "/BM", "/SMask", "/AIS", "/ca", "/CA", "/OP", "/op", "/TR", "/TR2") if key in values})
            if (not safe(state, isolated or allow_backdrop)
                    or knockout and not _normal(state) and not blended_fills):
                return False
            if used_modes is not None:
                mode = state.get("/BM", "/Normal")
                if isinstance(mode, list):
                    mode = mode[0] if mode else "/Normal"
                used_modes.add(str(mode).lstrip("/"))
        elif op == b"Do":
            if knockout:
                return False
            child = resources["/XObject"][args[0]].get_object()
            if (child.get("/Subtype") != "/Form" or not compositable_group(
                    child, child.get("/Resources", resources), reader, state, depth+1, isolated,
                    allow_backdrop, used_modes)):
                return False
        elif op in (b"cs", b"CS"):
            if str(args[0]) not in (UNIFORM_COLOR_SPACES if allow_backdrop
                                    else UNIFORM_COLOR_SPACES[:2]):
                return False
        elif knockout and op in (b"B", b"B*", b"b", b"b*"):
            return False  # Combined fill/stroke is one PDF paint, not two siblings.
        elif op not in allowed and not (allow_backdrop and op in (b"k", b"K")):
            return False
    return not stack


def path_opacities(page, drawings):
    """Flatten normal alpha groups only for independently painted paths.

    Source bounds include stroke expansion. A one-point margin keeps edges
    apart; intersecting bounds, combined fill/stroke and non-path paints retain
    the original compositing unit. Colorspace/mask safety is checked separately
    against the source Form by splittable_group(allow_alpha=True).
    """
    log = page.get_bboxlog()
    if any(kind not in ("fill-path", "stroke-path", "ignore-text") for kind, _ in log):
        return None
    active, groups, multipliers = [], [], {}
    for index, path in enumerate(drawings):
        level = path.get("level", 0)
        active = [group for group in active if group["level"] < level]
        if path["type"] == "group":
            opacity = float(path.get("opacity", 1))
            if (path.get("blendmode", "Normal") != "Normal" or path.get("knockout", False)
                    or not math.isfinite(opacity) or not 0 <= opacity <= 1):
                return None
            if opacity != 1:
                group = {"level": level, "opacity": opacity, "bounds": []}
                active.append(group)
                groups.append(group)
        elif path["type"] != "clip":
            if active:
                if path["type"] not in ("f", "s") or not 0 <= path["seqno"] < len(log):
                    return None
                bounds = fitz.Rect(log[path["seqno"]][1]) + (-1, -1, 1, 1)
                for group in active:
                    if any(bounds.intersects(previous) for previous in group["bounds"]):
                        return None
                    group["bounds"].append(bounds)
                multipliers[index] = math.prod(group["opacity"] for group in active)
    return multipliers if groups else None
