"""Transition IDs and pixel geometry shared by preview, video and players.

Expressions are internal numeric rules, translated to JavaScript and C++
by the same small grammar. Coordinates refer to integer pixel origins;
rectangles are half open. OBSLIDE effect IDs must retain their existing order.
"""
import ast
import json
import math
import struct
from functools import lru_cache
from itertools import product


from .slideshow_stretch import EFFECTS as STRETCH_EFFECTS
from .slideshow_polygon import EFFECTS as POLYGON_EFFECTS
from .slideshow_rounded import EFFECTS as ROUNDED_EFFECTS
from .slideshow_rotation import EFFECTS as ROTATION_EFFECTS
from .slideshow_pivot import EFFECTS as PIVOT_EFFECTS

RULES = (
    ("cut", "直接切换", "cut", {}),
    ("fade", "淡化", "fade", {"original": 119}),
    ("wipe-left", "向左擦除", "wipe", {"dx": 1, "original": 6}),
    ("wipe-right", "向右擦除", "wipe", {"dx": -1, "original": 5}),
    ("slide-left", "向左推出", "slide", {"dx": 1, "original": 130}),
    ("slide-right", "向右推出", "slide", {"dx": -1, "original": 129}),
    ("wipe-up", "向上擦除", "wipe", {"dy": 1, "original": 23}),
    ("wipe-down", "向下擦除", "wipe", {"dy": -1, "original": 22}),
    ("slide-up", "向上推出", "slide", {"dy": 1, "original": 134}),
    ("slide-down", "向下推出", "slide", {"dy": -1, "original": 133}),
    ("reveal-horizontal", "从中央向左右展开", "band", {"original": 11}),
    ("close-horizontal", "左右向中央收缩", "band", {"closing": True, "original": 12}),
    ("reveal-vertical", "从中央向上下展开", "band", {"vertical": True, "original": 28}),
    ("close-vertical", "上下向中央收缩", "band", {"vertical": True, "closing": True, "original": 29}),
    ("cover-left", "从右侧滑入", "cover", {"dx": 1, "original": 3}),
    ("cover-right", "从左侧滑入", "cover", {"dx": -1, "original": 4}),
    ("cover-up", "从底部滑入", "cover", {"dy": 1, "original": 20}),
    ("cover-down", "从顶部滑入", "cover", {"dy": -1, "original": 21}),
    ("cover-northwest", "从右下滑入", "cover", {"dx": 1, "dy": 1, "original": 39}),
    ("cover-southwest", "从右上滑入", "cover", {"dx": 1, "dy": -1, "original": 40}),
    ("cover-southeast", "从左上滑入", "cover", {"dx": -1, "dy": -1, "original": 41}),
    ("cover-northeast", "从左下滑入", "cover", {"dx": -1, "dy": 1, "original": 42}),
    ("reveal-box", "盒状展开", "box", {"original": 53}),
    ("close-box", "盒状收缩", "box", {"closing": True, "original": 54}),
    ("reveal-ellipse", "椭圆展开", "rounded", {"original": 84}),
    ("close-ellipse", "椭圆收缩", "rounded", {"original": 85}),
    ("reveal-diamond", "菱形展开", "polygon", {"original": 165}),
    ("close-diamond", "菱形收缩", "polygon", {"original": 166}),
    ("wipe-from-northwest", "从左上角擦除", "wipe", {"dx": -1, "dy": -1, "original": 43}),
    ("wipe-from-southwest", "从左下角擦除", "wipe", {"dx": -1, "dy": 1, "original": 44}),
    ("wipe-from-southeast", "从右下角擦除", "wipe", {"dx": 1, "dy": 1, "original": 45}),
    ("wipe-from-northeast", "从右上角擦除", "wipe", {"dx": 1, "dy": -1, "original": 46}),
    ("reveal-four-corners", "四角同时向中央擦除", "copies", {"original": 55}),
    ("slide-four-quarters", "四分区向中央滑入", "copies", {"original": 57}),
    ("blinds-vertical", "垂直百叶窗", "copies", {"original": 137}),
    ("blinds-horizontal", "水平百叶窗", "copies", {"original": 138}),
    ("uneven-blinds-left", "不等宽百叶从左展开", "copies", {"original": 139}),
    ("uneven-blinds-right", "不等宽百叶从右展开", "copies", {"original": 140}),
    ("uneven-blinds-top", "不等宽百叶从上展开", "copies", {"original": 141}),
    ("uneven-blinds-bottom", "不等宽百叶从下展开", "copies", {"original": 142}),
    ("rectangular-shred", "矩形碎片展开", "copies", {"original": 143}),
    ("rectangles-from-left", "矩形从左展开", "copies", {"original": 146}),
    ("rectangles-from-right", "矩形从右展开", "copies", {"original": 147}),
    ("rectangles-from-top", "矩形从上展开", "copies", {"original": 148}),
    ("rectangles-from-bottom", "矩形从下展开", "copies", {"original": 149}),
    ("bars-from-right", "条带从右展开", "copies", {"original": 60, "bars": (2, 0, 1, 0)}),
    ("bars-from-left", "条带从左展开", "copies", {"original": 61, "bars": (2, 0, 2, 0)}),
    ("bars-left-then-right", "条带先左后右展开", "copies", {"original": 62, "bars": (2, 0, 4, 0)}),
    ("bars-right-then-left", "条带先右后左展开", "copies", {"original": 63, "bars": (2, 0, 5, 0)}),
    ("bars-from-sides", "条带从左右展开", "copies", {"original": 64, "bars": (1, 0, 3, 0)}),
    ("bars-from-bottom", "条带从下展开", "copies", {"original": 71, "bars": (0, 2, 0, 1)}),
    ("bars-from-top", "条带从上展开", "copies", {"original": 72, "bars": (0, 2, 0, 2)}),
    ("bars-top-then-bottom", "条带先上后下展开", "copies", {"original": 73, "bars": (0, 2, 0, 4)}),
    ("bars-bottom-then-top", "条带先下后上展开", "copies", {"original": 74, "bars": (0, 2, 0, 5)}),
    ("bars-from-top-bottom", "条带从上下展开", "copies", {"original": 75, "bars": (0, 1, 0, 3)}),
    ("criss-cross-from-bottom-right", "交叉条带从右下展开", "copies", {"original": 86, "bars": (2, 2, 1, 1)}),
    ("criss-cross-from-top-right", "交叉条带从右上展开", "copies", {"original": 87, "bars": (2, 2, 1, 2)}),
    ("criss-cross-from-bottom-left", "交叉条带从左下展开", "copies", {"original": 88, "bars": (2, 2, 2, 1)}),
    ("criss-cross-from-top-left", "交叉条带从左上展开", "copies", {"original": 89, "bars": (2, 2, 2, 2)}),
    ("criss-cross-bounce-top-left", "交叉条带从左上往返展开", "copies", {"original": 90, "bars": (2, 2, 4, 4)}),
    ("criss-cross-bounce-bottom-left", "交叉条带从左下往返展开", "copies", {"original": 91, "bars": (2, 2, 4, 5)}),
    ("criss-cross-bounce-top-right", "交叉条带从右上往返展开", "copies", {"original": 92, "bars": (2, 2, 5, 4)}),
    ("criss-cross-bounce-bottom-right", "交叉条带从右下往返展开", "copies", {"original": 93, "bars": (2, 2, 5, 5)}),
    ("criss-cross-from-right-top-bottom", "交叉条带从右与上下展开", "copies", {"original": 94, "bars": (1, 1, 1, 3)}),
    ("criss-cross-from-left-top-bottom", "交叉条带从左与上下展开", "copies", {"original": 95, "bars": (1, 1, 2, 3)}),
    ("criss-cross-from-sides-bottom", "交叉条带从左右与下展开", "copies", {"original": 96, "bars": (1, 1, 3, 1)}),
    ("criss-cross-from-sides-top", "交叉条带从左右与上展开", "copies", {"original": 97, "bars": (1, 1, 3, 2)}),
    ("criss-cross-from-all-sides", "交叉条带从四边展开", "copies", {"original": 98, "bars": (1, 1, 3, 3)}),
    ("random-squares", "随机方块出现", "random", {"original": 128, "random": 1}),
    ("dissolve", "随机像素溶解", "random", {"original": 169, "random": 2}),
    ("random-bars-horizontal", "随机水平条带", "random", {"original": 170, "random": 3}),
    ("random-bars-vertical", "随机垂直条带", "random", {"original": 171, "random": 4}),
    ("channel-mix", "随机通道混合", "random", {"original": 172, "random": 5}),
    ("criss-cross-diagonal-intersection", "交叉条带从左下与右上展开", "copies",
     {"original": 99, "intersect": (86, 89)}),
    ("uneven-shred-bottom-right", "不规则条带从右下展开", "uneven", {"original": 100, "uneven": (1, 1)}),
    ("uneven-shred-top-right", "不规则条带从右上展开", "uneven", {"original": 101, "uneven": (1, 2)}),
    ("uneven-shred-bottom-left", "不规则条带从左下展开", "uneven", {"original": 102, "uneven": (2, 1)}),
    ("uneven-shred-top-left", "不规则条带从左上展开", "uneven", {"original": 103, "uneven": (2, 2)}),
    ("uneven-shred-right-middle", "不规则条带从右侧与上下中央展开", "uneven", {"original": 104, "uneven": (1, 3)}),
    ("uneven-shred-left-middle", "不规则条带从左侧与上下中央展开", "uneven", {"original": 105, "uneven": (2, 3)}),
    ("uneven-shred-bottom-middle", "不规则条带从底部与左右中央展开", "uneven", {"original": 106, "uneven": (3, 1)}),
    ("uneven-shred-top-middle", "不规则条带从顶部与左右中央展开", "uneven", {"original": 107, "uneven": (3, 2)}),
    ("uneven-shred-from-centre", "不规则条带从中央展开", "uneven", {"original": 108, "uneven": (3, 3)}),
    ("uneven-shred-to-centre", "不规则条带向中央展开", "uneven", {"original": 109, "uneven": (4, 4)}),
    ("uneven-shred-from-right", "不规则条带从右侧展开", "uneven", {"original": 65, "uneven": (1, 0)}),
    ("uneven-shred-from-left", "不规则条带从左侧展开", "uneven", {"original": 66, "uneven": (2, 0)}),
    ("uneven-shred-horizontal-out", "不规则条带从左右中央展开", "uneven", {"original": 67, "uneven": (3, 0)}),
    ("uneven-shred-horizontal-in", "不规则条带从左右边缘展开", "uneven", {"original": 68, "uneven": (4, 0)}),
    ("uneven-shred-from-bottom", "不规则条带从底部展开", "uneven", {"original": 76, "uneven": (0, 1)}),
    ("uneven-shred-from-top", "不规则条带从顶部展开", "uneven", {"original": 77, "uneven": (0, 2)}),
    ("uneven-shred-vertical-out", "不规则条带从上下中央展开", "uneven", {"original": 78, "uneven": (0, 3)}),
    ("uneven-shred-vertical-in", "不规则条带从上下边缘展开", "uneven", {"original": 79, "uneven": (0, 4)}),
    ("speckle-from-right", "散点从右侧出现", "uneven", {"original": 124, "uneven": (1, 0), "speckle": True}),
    ("speckle-from-left", "散点从左侧出现", "uneven", {"original": 125, "uneven": (2, 0), "speckle": True}),
    ("speckle-from-bottom", "散点从底部出现", "uneven", {"original": 126, "uneven": (0, 1), "speckle": True}),
    ("speckle-from-top", "散点从顶部出现", "uneven", {"original": 127, "uneven": (0, 2), "speckle": True}),
) + tuple((name, label, "stretch", {"original": number})
          for name, label, number in STRETCH_EFFECTS if number not in (14, 15, 31, 32)) + tuple(
              (name, label, "polygon", {"original": number})
              for name, label, number in POLYGON_EFFECTS if number not in (165, 166)) + tuple(
                  (name, label, "rounded", {"original": number})
                  for name, label, number in ROUNDED_EFFECTS if number not in (84, 85)) + tuple(
                      (name, label, "polygon", {"original": number, "rotation": True})
                      for name, label, number in ROTATION_EFFECTS) + tuple(
                          (name, label, "pivot", {"original": number})
                          for name, label, number in PIVOT_EFFECTS) + tuple(
                              (name, label, "stretch", {"original": number})
                              for name, label, number in STRETCH_EFFECTS if number in (14, 15, 31, 32)) + (
                                  ("pixelate", "像素化", "pixelate", {"original": 168}),)
EFFECTS = tuple(rule[0] for rule in RULES)
EFFECT_LABELS = tuple(rule[1] for rule in RULES)
COVER_DIRECTIONS = {name: (params.get("dx", 0), params.get("dy", 0))
                    for name, _, kind, params in RULES if kind == "cover"}
SHAPES = ("",)
RULESET_TAG = "OBTRANS22"
PLAYER_FORMAT = b"OBSLIDEE"
FIELDS = ("bx", "by", "ax", "ay", "left", "top", "right", "bottom")
COPY_FIELDS = ("left", "top", "right", "bottom", "ax", "ay")
INTERSECTION_FIELDS = (
    ("left", "max(a_left,b_left)"), ("top", "max(a_top,b_top)"),
    ("right", "min(a_right,b_right)"), ("bottom", "min(a_bottom,b_bottom)"),
)
_NUMERIC = {"__builtins__": {}, "floor": math.floor, "ceil": math.ceil, "round_even": round,
            "sqrt": math.sqrt, "abs": abs, "max": max, "min": min}
# The shipped TPicShow computes the longer edge first, then the shorter edge
# from that rounded result. Continuous elapsed time maps to the nearest
# integer percent here; the original timer/Step sequence is a separate feature.
QUANTIZATION = (
    ("percent", "floor(min(1,max(0,p))*100+0.5)"),
    ("major", "max(w,h)"),
    ("growth", "floor((major*percent+50)/100)"),
    ("other", "floor((growth*min(w,h)+major/2)/major)"),
    ("x", "growth if w>=h else other"),
    ("y", "other if w>=h else growth"),
)
FADE_WEIGHT = "floor((256*percent+50)/100)"
FADE_CHANNEL = "a+floor(weight*(b-a)/256)"
STEP_INCREMENT = "floor((step*elapsed+delay/2)/delay) if exact else step"
STEP_PROGRESS = "max(0,min(100,progress-increment if reverse else progress+increment))"
COPY_QUANTIZATION = (
    ("mx", "floor(x/2)"), ("my", "floor(y/2)"),
    ("mw", "floor(w/2)"), ("mh", "floor(h/2)"),
)
COPY_RULES = {
    55: (
        ("0", "0", "mx", "my", "0", "0"),
        ("0", "h-my", "mx", "h", "0", "0"),
        ("w-mx", "h-my", "w", "h", "0", "0"),
        ("w-mx", "0", "w", "my", "0", "0"),
    ),
    57: (
        ("max(0,mx-mw)", "0", "min(w,mx)", "mh", "mx-mw", "0"),
        ("mw", "max(0,my-mh)", "2*mw", "min(h,my)", "0", "my-mh"),
        ("w-mx", "mh", "min(w,w-mx+mw)", "2*mh", "w-mx-mw", "0"),
        ("0", "h-my", "mw", "min(h,h-my+mh)", "0", "h-my-mh"),
    ),
}
def _stripe(spacing, count, command):
    return ((("s", spacing), ("d", "floor((s*percent+50)/100)"), ("count", count)),
            (((("i", "count"),), command),))


def _rectangle_reveal(vertical=False, reverse=False):
    edge, growth = ("w", "y") if vertical else ("h", "x")
    extent = "h" if vertical else "w"
    start, end = ((f"{extent}-i*t-e", f"{extent}-i*t") if reverse else ("i*t", "i*t+e"))
    strip = ("-s+3*s*i-d", "0", "-s+3*s*i+d", "h", "0", "0") if vertical else (
        "0", "-s+3*s*i-d", "w", "-s+3*s*i+d", "0", "0")
    reveal = ("0", start, "w", end, "0", "0") if vertical else (
        start, "0", end, "h", "0", "0")
    return ((("s", f"floor({edge}/20)"), ("t", growth),
             ("d", "floor((s*percent+50)/100)"), ("e", "floor((t*percent+50)/100)"),
             ("strips", f"ceil(({edge}+s)/(3*s)) if min(s,t)>0 else 0"),
             ("reveals", f"ceil({extent}/t) if min(s,t)>0 else 0")),
            (((("i", "strips"),), strip), ((("i", "reveals"),), reveal)))


def _bar_axis(factor, mode, vertical=False):
    """CreateBarRgn's ordered strip calls; direction changes after one edge."""
    extent, cross, growth = ("h", "w", "y") if vertical else ("w", "h", "x")
    u, offset, count, repeats = ("v", "oy", "ny", "cy") if vertical else ("u", "ox", "nx", "cx")
    row = f"({offset}+2*d*i)"
    if mode == 3:
        pairs = (("0", f"{row}+d", u, f"{row}+2*d"),
                 (f"{extent}-{u}", row, extent, f"{row}+d"))
        if vertical:
            pairs = pairs[::-1]
        commands = "2"
    else:
        early = (f"{extent}-{u}", row, extent, f"{row}+d") if mode in (1, 5) else (
            "0", row, u, f"{row}+d")
        late = (f"2*{extent}-{u}", row, extent, f"{row}+d") if mode in (1, 4) else (
            "0", row, f"{u}-{extent}", f"{row}+d")
        first = tuple(f"{b} if {u}>{extent} else {a}" for a, b in zip(early, late))
        pairs = (first, ("0", f"{row}-d", extent, row))
        commands = f"2 if {u}>{extent} else 1"
    rectangle = tuple(f"({a}) if j<1 else ({b})" for a, b in zip(*pairs))
    if vertical:
        rectangle = tuple(rectangle[i] for i in (1, 0, 3, 2))
    bindings = ((u, f"{factor}*{growth}"), (offset, f"d if {u}>{extent} else 0"),
                (count, f"ceil(({cross}+d-{offset})/(2*d))"), (repeats, commands))
    return bindings, (((("i", count), ("j", repeats)), rectangle + ("0", "0")),)


def _bars(xfactor, yfactor, xmode, ymode):
    bindings, loops = [("d", "floor(min(w,h)/50)+1")], []
    for factor, mode, vertical in ((xfactor, xmode, False), (yfactor, ymode, True)):
        if mode:
            axis_bindings, axis_loops = _bar_axis(factor, mode, vertical)
            bindings.extend(axis_bindings)
            loops.extend(axis_loops)
    return tuple(bindings), tuple(loops)


# Ordered bindings and loops define AddRect calls, including nested grids.
# Empty regions and zero-area rectangles preserve the original behavior.
REGION_RULES = {
    137: _stripe("floor(w/40)+1", "ceil(w/(2*s))",
                 ("s+2*s*i-d", "0", "s+2*s*i+d", "h", "0", "0")),
    138: _stripe("floor(h/40)+1", "ceil(h/(2*s))",
                 ("0", "s+2*s*i-d", "w", "s+2*s*i+d", "0", "0")),
    139: _stripe("x", "ceil(w/s) if s>0 else 0",
                 ("i*s", "0", "i*s+d", "h", "0", "0")),
    140: _stripe("x", "ceil(w/s) if s>0 else 0",
                 ("w-i*s-d", "0", "w-i*s", "h", "0", "0")),
    141: _stripe("y", "ceil(h/s) if s>0 else 0",
                 ("0", "i*s", "w", "i*s+d", "0", "0")),
    142: _stripe("y", "ceil(h/s) if s>0 else 0",
                 ("0", "h-i*s-d", "w", "h-i*s", "0", "0")),
    143: ((("s", "floor(min(w,h)/10)+1"), ("d", "floor((s*percent+50)/100)"),
           ("columns", "ceil(w/(2*s))"), ("rows", "ceil(h/(2*s))")),
          (((("i", "columns"), ("j", "rows")),
            ("s+2*s*i-d", "s+2*s*j-d", "s+2*s*i+d", "s+2*s*j+d", "0", "0")),)),
    146: _rectangle_reveal(),
    147: _rectangle_reveal(reverse=True),
    148: _rectangle_reveal(vertical=True),
    149: _rectangle_reveal(vertical=True, reverse=True),
}
REGION_RULES.update({params["original"]: _bars(*params["bars"])
                     for _, _, _, params in RULES if "bars" in params})
REGION_INTERSECTIONS = {params["original"]: params["intersect"]
                        for _, _, _, params in RULES if "intersect" in params}


@lru_cache(None)
def expression(source, language, names=()):
    """Translate only the arithmetic grammar used by our constant rules."""
    if language not in ("js", "cpp"):
        raise ValueError(language)
    aliases = dict(names)
    operators = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/"}
    comparisons = {ast.Lt: "<", ast.LtE: "<=", ast.GtE: ">=", ast.Gt: ">", ast.Eq: "=="}

    def emit(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return str(float(node.value)) if language == "cpp" else str(node.value)
        if isinstance(node, ast.Name):
            return aliases.get(node.id, node.id)
        if isinstance(node, ast.BinOp) and type(node.op) in operators:
            return "(" + emit(node.left) + operators[type(node.op)] + emit(node.right) + ")"
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return "(-" + emit(node.operand) + ")"
        if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in comparisons:
            op = comparisons[type(node.ops[0])]
            a, b = emit(node.left), emit(node.comparators[0])
            return "(" + a + op + b + ")"
        if isinstance(node, ast.IfExp):
            return "(" + emit(node.test) + "?" + emit(node.body) + ":" + emit(node.orelse) + ")"
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in (
                "floor", "ceil", "sqrt", "abs", "max", "min", "round_even"):
            name = node.func.id
            prefix = "Math." if language == "js" else "std::" if language == "cpp" else ""
            if name == "round_even":
                return "transitionRoundEven("+",".join(emit(arg) for arg in node.args)+")"
            return prefix + name + "(" + ",".join(emit(arg) for arg in node.args) + ")"
        raise ValueError("Unsupported transition expression: " + source)

    return emit(ast.parse(source, mode="eval").body)


@lru_cache(None)
def formulas(effect):
    _, _, kind, params = RULES[EFFECTS.index(effect)]
    values = dict.fromkeys(FIELDS, "0")
    values.update(right="w", bottom="h")
    dx, dy = params.get("dx", 0), params.get("dy", 0)
    if kind in ("cover", "slide"):
        values.update(ax=f"{dx}*(w-x)", ay=f"{dy}*(h-y)",
                      left="max(0,ax)", top="max(0,ay)",
                      right="min(w,ax+w)", bottom="min(h,ay+h)")
        if kind == "slide":
            values.update(bx=f"{-dx}*x", by=f"{-dy}*y")
    elif kind == "wipe":
        if dx:
            values.update(left="w-x" if dx > 0 else "0", right="w" if dx > 0 else "x")
        if dy:
            values.update(top="h-y" if dy > 0 else "0", bottom="h" if dy > 0 else "y")
    elif kind == "band":
        extent, growth = ("h", "y") if params.get("vertical") else ("w", "x")
        if params.get("closing"):
            start = f"0 if percent>=100 else floor({growth}/2)"
            end = f"0 if percent>=100 else {extent}-floor({growth}/2)"
        else:
            start = f"floor(({extent}-{growth})/2)"
            end = f"{start}+{growth}"
        values.update({"top" if params.get("vertical") else "left": start,
                       "bottom" if params.get("vertical") else "right": end})
    elif kind == "box":
        if params.get("closing"):
            values.update(left="0 if percent>=100 else floor(x/2)",
                          top="0 if percent>=100 else floor(y/2)",
                          right="0 if percent>=100 else w-floor(x/2)",
                          bottom="0 if percent>=100 else h-floor(y/2)")
        else:
            values.update(left="floor((w-x)/2)", top="floor((h-y)/2)",
                          right="left+x", bottom="top+y")
    return values


@lru_cache(None)
def _compiled(source):
    return compile(source, "<slideshow rule>", "eval")


def calculate(source, values):
    return eval(_compiled(source), _NUMERIC, values)


def quantized_progress(progress):
    return int(calculate(QUANTIZATION[0][1], {"p": progress}))


def video_progress(progress):
    """Retain the float32 progress lattice shared by video and generated players."""
    return 1 - struct.unpack("f", struct.pack("f", 1-progress))[0]


def fade_weight(progress):
    percent = calculate(QUANTIZATION[0][1], {"p": progress})
    return calculate(FADE_WEIGHT, {"percent": percent})


def advance(progress, step, delay, elapsed, exact=True, reverse=False):
    """One original UpdateProgress callback; no fractional carry between calls."""
    values = dict(progress=progress, step=step, delay=delay, elapsed=elapsed,
                  exact=exact, reverse=reverse)
    values["increment"] = calculate(STEP_INCREMENT, values)
    return int(calculate(STEP_PROGRESS, values))


def _region_copies(number, values):
    if number in REGION_INTERSECTIONS:
        first, second = REGION_INTERSECTIONS[number]
        copies = []
        for a in _region_copies(first, values):
            for b in _region_copies(second, values):
                local = {prefix+key: value for prefix, row in (("a_", a), ("b_", b))
                         for key, value in zip(COPY_FIELDS[:4], row)}
                rectangle = tuple(calculate(source, local) for _, source in INTERSECTION_FIELDS)
                if rectangle[0] < rectangle[2] and rectangle[1] < rectangle[3]:
                    copies.append(rectangle + (0, 0))
        return tuple(copies)
    local = dict(values)
    bindings, loops = REGION_RULES[number]
    for key, source in bindings:
        local[key] = calculate(source, local)
    copies = []
    for indices, command in loops:
        for positions in product(*(range(int(local[count])) for _, count in indices)):
            row = dict(local, **dict(zip((name for name, _ in indices), positions)))
            copies.append(tuple(calculate(source, row) for source in command))
    return tuple(copies)


def intersection_layers(effect, width, height, progress):
    """Original region operands, before RGN_AND, for equivalent mask drawing."""
    number = RULES[EFFECTS.index(effect)][3].get("original")
    values = dict(w=width, h=height, p=progress)
    for key, source in QUANTIZATION:
        values[key] = calculate(source, values)
    return tuple(_region_copies(operand, values) for operand in REGION_INTERSECTIONS[number])


def geometry(effect, width, height, progress):
    _, _, kind, params = RULES[EFFECTS.index(effect)]
    values = dict(w=width, h=height, p=progress)
    if params.get("original"):
        for key, source in QUANTIZATION:
            values[key] = calculate(source, values)
        progress = values["percent"]/100
    else:
        progress = video_progress(progress)
    values.update(p=progress, amount=1-progress if params.get("closing") else progress,
                  multiple=kind == "copies")
    for key, source in formulas(effect).items():
        values[key] = calculate(source, values)
    if params.get("original") in COPY_RULES:
        for key, source in COPY_QUANTIZATION:
            values[key] = calculate(source, values)
        values["copies"] = tuple(tuple(calculate(source, values) for source in command)
                                 for command in COPY_RULES[params["original"]])
    elif params.get("original") in REGION_RULES or params.get("original") in REGION_INTERSECTIONS:
        values["copies"] = _region_copies(params["original"], values)
    return values


def player_geometry(language):
    """Generate native/player functions from the same expressions."""
    if language not in ("js", "cpp"):
        raise ValueError(language)
    cpp = language == "cpp"
    output = [
        "#pragma once\n#include <algorithm>\n#include <cmath>\n#include <cstddef>\n#include <vector>\n"
        f'inline constexpr wchar_t transitionWindowClass[]=L"OfficeToolsSlides-{RULESET_TAG}";\n'
        f'inline constexpr char transitionPayloadTag[]="{PLAYER_FORMAT.decode()}";\n'
        f"inline constexpr unsigned transitionMaxEffect={len(EFFECTS)-1};\n"
        "struct TransitionCopy { double left,top,right,bottom,ax,ay; };\n"
        "struct TransitionGeometry { double bx,by,ax,ay,left,top,right,bottom,amount; int shape; bool closing,multiple; };\n"
        "inline TransitionGeometry transitionGeometry(int id,double w,double h,double p) {"
        if cpp else "function transitionGeometry(id,w,h,p){",
        "switch(id){",
    ]
    for index, (name, _, kind, params) in enumerate(RULES):
        output.append(f"case {index}: {{")
        if params.get("original"):
            for key, source in QUANTIZATION:
                # A horizontal/vertical effect uses only one of the two edges.
                declaration = "[[maybe_unused]] const double " if cpp else "const "
                output.append(declaration + key + "=" +
                              expression(source, language) + ";")
            output.append("p=percent/100;")
        else:
            output.append("p=1-double(float(1-p));" if cpp else "p=1-Math.fround(1-p);")
        output.append(("const double " if cpp else "const ") + "amount=" +
                      ("1-p" if params.get("closing") else "p") + ";")
        for key, source in formulas(name).items():
            output.append(("const double " if cpp else "const ") + key + "=" + expression(source, language) + ";")
        fields = (",".join(FIELDS) + f",amount,{SHAPES.index(params.get('shape', ''))},"
                  + str(bool(params.get("closing"))).lower() + "," + str(kind == "copies").lower())
        output.append("return {" + fields + "};}" if cpp else "return [" + fields + "];}")
    output.append("default: " + ("return {};" if cpp else "throw new Error('Invalid transition');") + "}}")
    output.append("inline std::vector<TransitionCopy> transitionCopies(int id,double w,double h,double p){"
                  if cpp else "function transitionCopies(id,w,h,p){")
    output.append("switch(id){")
    original_ids = {params.get("original"): index for index, (_, _, _, params) in enumerate(RULES)
                    if params.get("original")}
    for index, (_, _, _, params) in enumerate(RULES):
        if "intersect" in params:
            first, second = (original_ids[number] for number in params["intersect"])
            output.append(f"case {index}: {{")
            output.append(("const auto " if cpp else "const ") +
                          f"first=transitionCopies({first},w,h,p),second=transitionCopies({second},w,h,p);")
            output.append("std::vector<TransitionCopy> result;" if cpp else "const result=[];")
            output.append("for(const auto& a:first){for(const auto& b:second){" if cpp else
                          "for(const a of first){for(const b of second){")
            aliases = tuple((prefix+"_"+key, prefix+"."+key if cpp else f"{prefix}[{i}]")
                            for prefix in ("a", "b") for i, key in enumerate(COPY_FIELDS[:4]))
            for key, source in INTERSECTION_FIELDS:
                output.append(("const double " if cpp else "const ") + key + "=" +
                              expression(source, language, aliases) + ";")
            output.append("if(left<right&&top<bottom)" +
                          ("result.push_back({left,top,right,bottom,0,0});" if cpp else
                           "result.push([left,top,right,bottom,0,0]);"))
            output.append("}}return result;}")
            continue
        commands = COPY_RULES.get(params.get("original"), ())
        region = REGION_RULES.get(params.get("original"))
        if not commands and not region:
            continue
        output.append(f"case {index}: {{")
        bindings = region[0] if region else COPY_QUANTIZATION
        for key, source in QUANTIZATION + bindings:
            declaration = "[[maybe_unused]] const double " if cpp else "const "
            output.append(declaration + key + "=" + expression(source, language) + ";")
        if region:
            output.append("std::vector<TransitionCopy> result;" if cpp else "const result=[];")
            for indices, command in region[1]:
                for name, count in indices:
                    output.append(f"for({'int' if cpp else 'let'} {name}=0;{name}<{count};++{name}){{")
                row = ",".join(expression(source, language) for source in command)
                output.append("result.push_back({" + row + "});" if cpp else "result.push([" + row + "]);")
                output.extend("}" for _ in indices)
            output.append("return result;}")
            continue
        commands = [(("{" if cpp else "[") + ",".join(expression(source, language) for source in row)
                     + ("}" if cpp else "]")) for row in commands]
        output.append(("return {" if cpp else "return [") + ",".join(commands) +
                      ("};}" if cpp else "];}"))
    output.append("default: " + ("return {};" if cpp else "return [];") + "}}")
    output.append("inline int transitionQuantizedProgress(double p){"
                  if cpp else "function transitionQuantizedProgress(p){")
    output.append("return " + expression(QUANTIZATION[0][1], language) + ";}")
    output.append("inline int transitionFadeWeight(double p){"
                  if cpp else "function transitionFadeWeight(p){")
    output.append(("const double " if cpp else "const ") + "percent=" +
                  expression(QUANTIZATION[0][1], language) + ";")
    output.append("return " + expression(FADE_WEIGHT, language) + ";}")
    output.append("inline int transitionFadeChannel(double a,double b,double weight){"
                  if cpp else "function transitionFadeChannel(a,b,weight){")
    output.append("return " + expression(FADE_CHANNEL, language) + ";}")
    output.append("inline int transitionAdvance(double progress,double step,double delay,"
                  "double elapsed,bool exact,bool reverse=false){"
                  if cpp else "function transitionAdvance(progress,step,delay,elapsed,exact,reverse=false){")
    output.append(("const double " if cpp else "const ") + "increment=" +
                  expression(STEP_INCREMENT, language) + ";")
    output.append("return " + expression(STEP_PROGRESS, language) + ";}")
    if not cpp:
        output.append("const transitionIDs=" + json.dumps({name: i for i, name in enumerate(EFFECTS)}) + ";")
    from .slideshow_random import player_random
    output.append(player_random(language))
    from .slideshow_uneven import player_uneven
    output.append(player_uneven(language))
    from .slideshow_stretch import player as player_stretch
    output.append(player_stretch(language))
    from .slideshow_polygon import player as player_polygon
    output.append(player_polygon(language))
    from .slideshow_rounded import player as player_rounded
    output.append(player_rounded(language))
    from .slideshow_pivot import player as player_pivot
    output.append(player_pivot(language))
    from .slideshow_region import player as player_region
    output.append(player_region(language))
    from .slideshow_pixelate import player as player_pixelate
    output.append(player_pixelate(language))
    output.append(("inline bool transitionHasPixelate(int id){" if cpp else
                   "function transitionHasPixelate(id){") +
                  f"return id=={EFFECTS.index('pixelate')};" + "}")
    return "\n".join(output)
