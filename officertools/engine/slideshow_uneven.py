"""CreateUnevenRgn/CreateSpeckleRgn geometry and advancing renderer state.

Original SetProgress skips equal percentages. Each changed percentage draws
once and advances the global Delphi RNG; we retain that callback behavior in
an isolated state seeded from the rendered incoming bitmap's portable CRC32.
Window redraw and pause reuse the most recent region. A resize rebuilds it.
"""
from .slideshow_rules import RULES, EFFECTS, QUANTIZATION, calculate, expression
from .slideshow_random import next_random, advance_random

AXIS = (
    ("extent", "h if vertical else w"),
    ("cross", "w if vertical else h"),
    ("growth", "y if vertical else x"),
    ("spacing", "floor(min(w,h)/200)+1"),
    ("jitter", "floor(extent/10) if growth<extent else 0"),
    ("middle", "floor(extent/2)"),
)
STRIP = (
    ("amount", "growth+random-jitter"),
    ("half", "ceil(amount/2) if amount<0 else floor(amount/2)"),
    ("edge", "origin+spacing+cross-floor(cross/spacing)*spacing"),
)
RANGES = {
    1: (("extent-amount", "extent"),),
    2: (("0", "amount"),),
    3: (("middle-half", "middle"), ("middle", "middle+half")),
    4: (("extent-half", "extent"), ("0", "half")),
}
SPECKLE_QUANTIZATION = (
    ("tile", "max(2,floor(jitter/20))"),
    ("stride", "floor(tile/2)"),
    ("count", "floor(jitter/tile)"),
    ("threshold", "floor(3*jitter/(4*tile))"),
)
SPECKLE_BASE = ("extent-growth if mode==1 else 0", "extent if mode==1 else growth")
SPECKLE_FRAGMENT = (
    "extent-growth-distance*tile if mode==1 else growth+(distance-1)*tile",
    "extent-growth-(distance-1)*tile if mode==1 else growth+distance*tile",
)
SPECKLE_ACCEPT = "1 if distance<=threshold else 0"
RANDOM_CALLS = "ceil(cross/stride)*count if speckle else ceil(cross/spacing)"


def axes(effect):
    return RULES[EFFECTS.index(effect)][3].get("uneven", (0, 0))


def random_call_count(effect, size, percent):
    """Count original draws without allocating discarded region rectangles."""
    if percent in (0, 100):
        return 0
    values = dict(w=size[0], h=size[1], p=percent/100,
                  speckle=RULES[EFFECTS.index(effect)][3].get("speckle", False),
                  stride=1, count=0)
    for key, source in QUANTIZATION:
        values[key] = int(calculate(source, values))
    calls = 0
    for vertical, mode in enumerate(axes(effect)):
        if not mode:
            continue
        values["vertical"] = vertical
        for key, source in AXIS:
            values[key] = int(calculate(source, values))
        if values["speckle"]:
            for key, source in SPECKLE_QUANTIZATION:
                values[key] = int(calculate(source, values))
        calls += int(calculate(RANDOM_CALLS, values))
    return calls


def rectangles(effect, size, progress, seed):
    """One original draw, including zero-range Random calls and empty rectangles."""
    values = dict(w=size[0], h=size[1], p=progress)
    for key, source in QUANTIZATION:
        values[key] = int(calculate(source, values))
    if values["percent"] in (0, 100):
        return (), seed
    result = []
    speckle = RULES[EFFECTS.index(effect)][3].get("speckle", False)

    def append_range(start, end):
        a, b = int(calculate(start, values)), int(calculate(end, values))
        result.append((values["origin"], a, values["edge"], b) if values["vertical"] else
                      (a, values["origin"], b, values["edge"]))

    for vertical, mode in enumerate(axes(effect)):
        if not mode:
            continue
        values["vertical"], values["mode"] = vertical, mode
        for key, source in AXIS:
            values[key] = int(calculate(source, values))
        if speckle:
            for key, source in SPECKLE_QUANTIZATION:
                values[key] = int(calculate(source, values))
            for origin in range(0, values["cross"], values["stride"]):
                values["origin"], values["edge"] = origin, origin+values["tile"]
                append_range(*SPECKLE_BASE)
                for distance in range(values["count"], 0, -1):
                    values["distance"] = distance
                    random, seed = next_random(seed, distance)
                    if random <= calculate(SPECKLE_ACCEPT, values):
                        append_range(*SPECKLE_FRAGMENT)
            continue
        for origin in range(0, values["cross"], values["spacing"]):
            values["origin"] = origin
            values["random"], seed = next_random(seed, 2*values["jitter"])
            for key, source in STRIP:
                values[key] = int(calculate(source, values))
            for start, end in RANGES[mode]:
                append_range(start, end)
    return tuple(result), seed


class UnevenTransition:
    def __init__(self, effect, size, seed, checkpoint=None):
        if not any(axes(effect)):
            raise ValueError("请选择不规则条带或散点转场。")
        self.effect, self.size, self.seed = effect, size, seed
        self.initial_seed = seed
        self.percent, self.copies = 0, ()
        self.checkpoint = checkpoint

    def update(self, progress):
        percent = int(calculate(QUANTIZATION[0][1], {"p": progress}))
        if percent != self.percent:
            if self.checkpoint:
                self.checkpoint()
            self.copies, self.seed = rectangles(self.effect, self.size, percent/100, self.seed)
            self.percent = percent
        return self.copies

    def update_duration(self, progress):
        """Sample the original 1% sequence regardless of refresh rate or seek."""
        percent = int(calculate(QUANTIZATION[0][1], {"p": progress}))
        if percent == self.percent:
            return self.copies
        if percent < self.percent:
            self.seed, self.percent, self.copies = self.initial_seed, 0, ()
        calls = sum(random_call_count(self.effect, self.size, skipped)
                    for skipped in range(self.percent+1, percent))
        self.seed = advance_random(self.seed, calls)
        return self.update(percent/100)

    def frame(self, before, after, progress):
        from PIL import Image, ImageDraw
        if before.size != self.size or after.size != self.size:
            raise ValueError("随机转场图片尺寸已改变，请重新准备转场。")
        self.update(progress)
        if self.percent in (0, 100):
            return (after if self.percent == 100 else before).copy()
        with Image.new("L", self.size) as mask:
            drawing = ImageDraw.Draw(mask)
            for left, top, right, bottom in self.copies:
                if left < right and top < bottom:
                    drawing.rectangle((left, top, right-1, bottom-1), fill=255)
            return Image.composite(after, before, mask)

    def close(self):
        self.copies, self.checkpoint = (), None


def player_uneven(language):
    """Generate numeric strip rules once; the players supply progress callbacks."""
    cpp = language == "cpp"

    def append_range(start, end):
        a, b = expression(start, language), expression(end, language)
        if cpp:
            a, b = f"double({a})", f"double({b})"
        origin, edge = ("double(origin)", "double(edge)") if cpp else ("origin", "edge")
        horizontal, vertical = f"{a},{origin},{b},{edge},0,0", f"{origin},{a},{edge},{b},0,0"
        return "if(vertical)" + (
            "plan.copies.push_back({" + vertical + "});else plan.copies.push_back({" + horizontal + "});"
            if cpp else "plan.copies.push([" + vertical + "]);else plan.copies.push([" + horizontal + "]);")

    output = [
        "inline std::array<int,2> transitionUnevenAxes(int id){switch(id){" if cpp else
        "function transitionUnevenAxes(id){switch(id){"
    ]
    for index, (_, _, _, params) in enumerate(RULES):
        if "uneven" in params:
            pair = ",".join(map(str, params["uneven"]))
            output.append(f"case {index}:return " + ("{" if cpp else "[") + pair + ("};" if cpp else "];"))
    output.append("default:return " + ("{0,0};}}" if cpp else "[0,0];}}"))
    output.append("inline bool transitionUnevenSpeckle(int id){switch(id){" if cpp else
                  "function transitionUnevenSpeckle(id){switch(id){")
    for index, (_, _, _, params) in enumerate(RULES):
        if params.get("speckle"):
            output.append(f"case {index}:return true;")
    output.append("default:return false;}}")
    if cpp:
        output.append("struct TransitionUnevenPlan {int id=0,w=0,h=0,percent=0;"
                      "uint32_t seed=0,initialSeed=0;std::vector<TransitionCopy> copies;};")
    output.append("inline TransitionUnevenPlan transitionPrepareUneven(int id,int w,int h,uint32_t seed){"
                  "TransitionUnevenPlan plan;plan.id=id;plan.w=w;plan.h=h;plan.seed=plan.initialSeed=seed;return plan;}"
                  if cpp else
                  "function transitionPrepareUneven(id,w,h,seed){return {id,w,h,seed,initialSeed:seed,percent:0,copies:[]};}")
    output.append("inline const std::vector<TransitionCopy>& transitionUpdateUneven(TransitionUnevenPlan& plan,double p){"
                  if cpp else "function transitionUpdateUneven(plan,p){")
    output.append(("const int " if cpp else "const ") +
                  "percent=" + expression(QUANTIZATION[0][1], language) + ";"
                  "if(percent==plan.percent)return plan.copies;plan.percent=percent;")
    output.append("plan.copies.clear();" if cpp else "plan.copies=[];")
    output.append("if(percent<=0||percent>=100)return plan.copies;")
    output.append(("const double " if cpp else "const ") + "w=plan.w,h=plan.h;")
    for key, source in QUANTIZATION[1:]:
        output.append(("const double " if cpp else "const ") + key + "=" + expression(source, language) + ";")
    output.append(("const auto " if cpp else "const ") + "axes=transitionUnevenAxes(plan.id);")
    output.append(("const bool " if cpp else "const ") + "speckle=transitionUnevenSpeckle(plan.id);")
    output.append(f"for({'int' if cpp else 'let'} vertical=0;vertical<2;++vertical){{"
                  + ("const int " if cpp else "const ") + "mode=axes[vertical];if(!mode)continue;")
    for key, source in AXIS:
        output.append(("const int " if cpp else "const ") + key + "=" + expression(source, language) + ";")
    output.append("if(speckle){")
    for key, source in SPECKLE_QUANTIZATION:
        output.append(("const int " if cpp else "const ") + key + "=" + expression(source, language) + ";")
    output.append(f"for({'int' if cpp else 'let'} origin=0;origin<cross;origin+=stride){{"
                  + ("const int " if cpp else "const ") + "edge=origin+tile;")
    output.append(append_range(*SPECKLE_BASE))
    output.append(f"for({'int' if cpp else 'let'} distance=count;distance>0;--distance){{"
                  + ("const int " if cpp else "const ") + "random=transitionRandomNext("
                  + ("plan.seed," if cpp else "plan,") + "distance);if(random>" +
                  expression(SPECKLE_ACCEPT, language) + ")continue;")
    output.append(append_range(*SPECKLE_FRAGMENT))
    output.append("}}continue;}")
    output.append(f"for({'int' if cpp else 'let'} origin=0;origin<cross;origin+=spacing){{"
                  + ("const int " if cpp else "const ") + "random=transitionRandomNext("
                  + ("plan.seed," if cpp else "plan,") + "2*jitter);")
    for key, source in STRIP:
        output.append(("const int " if cpp else "const ") + key + "=" + expression(source, language) + ";")
    output.append("switch(mode){")
    for mode, pairs in RANGES.items():
        output.append(f"case {mode}:")
        for start, end in pairs:
            output.append(append_range(start, end))
        output.append("break;")
    output.append("}}}return plan.copies;}")
    output.append("inline uint64_t transitionUnevenRandomCalls(const TransitionUnevenPlan& plan,int percent){"
                  if cpp else "function transitionUnevenRandomCalls(plan,percent){")
    output.append("if(percent<=0||percent>=100){return 0;}\n"
                  + ("const double " if cpp else "const ") + "w=plan.w,h=plan.h;")
    for key, source in QUANTIZATION[1:]:
        output.append(("const double " if cpp else "const ") + key + "=" + expression(source, language) + ";")
    output.append(("const auto " if cpp else "const ") + "axes=transitionUnevenAxes(plan.id);"
                  + ("const bool " if cpp else "const ") + "speckle=transitionUnevenSpeckle(plan.id);"
                  + ("uint64_t " if cpp else "let ") + "calls=0;")
    output.append(f"for({'int' if cpp else 'let'} vertical=0;vertical<2;++vertical){{if(!axes[vertical])continue;")
    # Only the values used in the call count are emitted; other AXIS values
    # would be unused in C++ and could mask a strict compiler warning.
    for key, source in AXIS:
        if key in ("extent", "cross", "growth", "spacing", "jitter"):
            output.append(("const int " if cpp else "const ") + key + "=" + expression(source, language) + ";")
    output.append("if(speckle){")
    for key, source in SPECKLE_QUANTIZATION:
        if key != "threshold":
            output.append(("const int " if cpp else "const ") + key + "=" + expression(source, language) + ";")
    output.append("calls+=" + ("uint64_t" if cpp else "") + "(" +
                  expression(RANDOM_CALLS, language) + ");"
                  "}else {const " + ("int " if cpp else "") + "stride=1,count=0;"
                  "calls+=" + expression(RANDOM_CALLS, language) + ";}}return calls;}")
    output.append("inline const std::vector<TransitionCopy>& transitionUpdateUnevenDuration(TransitionUnevenPlan& plan,double p){"
                  if cpp else "function transitionUpdateUnevenDuration(plan,p){")
    output.append(("const int " if cpp else "const ") + "percent=" +
                  expression(QUANTIZATION[0][1], language) + ";"
                  "if(percent==plan.percent){return plan.copies;}\n"
                  "if(percent<plan.percent){plan.seed=plan.initialSeed;plan.percent=0;"
                  + ("plan.copies.clear();" if cpp else "plan.copies=[];") + "}"
                  + ("uint64_t " if cpp else "let ") + "calls=0;"
                  f"for({'int' if cpp else 'let'} skipped=plan.percent+1;skipped<percent;++skipped)"
                  "calls+=transitionUnevenRandomCalls(plan,skipped);"
                  "plan.seed=transitionRandomAdvance(plan.seed,calls);"
                  "return transitionUpdateUneven(plan,percent/100.0);}")
    return "\n".join(output)
