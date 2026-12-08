"""Original rounded regions, generated from one integer recurrence."""

EFFECTS = (
    ("curved-from-left", "曲线从左展开", 58),
    ("curved-from-right", "曲线从右展开", 59),
    ("curved-from-top", "曲线从上展开", 69),
    ("curved-from-bottom", "曲线从下展开", 70),
    ("curved-from-top-left", "曲线从左上展开", 80),
    ("curved-from-top-right", "曲线从右上展开", 81),
    ("curved-from-bottom-left", "曲线从左下展开", 82),
    ("curved-from-bottom-right", "曲线从右下展开", 83),
    ("reveal-ellipse", "椭圆展开", 84),
    ("close-ellipse", "椭圆收缩", 85),
    ("circular-shred", "圆形碎片展开", 153),
)
HALVES = (("mw", "floor(w/2)"), ("mh", "floor(h/2)"))
# Bindings, loops, round-rectangle arguments, initial full rectangle, XOR.
RULES = {
    58: ((), (), (("-2*w", 0, "2*x", "h+1", "2*w", "2*w"),), False, False),
    59: ((), (), (("w-2*x", 0, "3*w", "h+1", "2*w", "2*w"),), False, False),
    69: ((), (), ((0, "-2*h", "w+1", "2*y", "2*h", "2*h"),), False, False),
    70: ((), (), ((0, "h-2*y", "w+1", "3*h", "2*h", "2*h"),), False, False),
    80: ((), (), (("-w", "-h", "floor(3*x/2)", "floor(3*y/2)", "2*w", "2*h"),), False, False),
    81: ((), (), (("w-floor(3*x/2)", "-h", "2*w", "floor(3*y/2)", "2*w", "2*h"),), False, False),
    82: ((), (), (("-w", "h-floor(3*y/2)", "floor(3*x/2)", "2*h", "2*w", "2*h"),), False, False),
    83: ((), (), (("w-floor(3*x/2)", "h-floor(3*y/2)", "2*w", "2*h", "2*w", "2*h"),), False, False),
    84: (HALVES, (), (("mw-x", "mh-y", "mw+x", "mh+y",
                       "floor(9*x/5)", "floor(9*y/5)"),), False, False),
    85: (HALVES, (), (("x-mw", "y-mh", "3*mw-x", "3*mh-y",
                       "floor(9*(w-x)/5)", "floor(9*(h-y)/5)"),), True, True),
    153: ((("s", "floor(min(w,h)/10)+1"), ("d", "floor((3*s*percent+100)/200)")),
          (("i", "w", "2*s"), ("j", "h", "2*s")),
          (("i+s-d", "j+s-d", "i+s+d", "j+s+d", "2*d", "2*d"),), False, False),
}
INIT = (
    ("l", "min(left,right)"), ("t", "min(top,bottom)"),
    ("r", "max(left,right)-1"), ("b", "max(top,bottom)-1"),
    ("ew", "min(r-l,abs(ellipse_width))"), ("eh", "min(b-t,abs(ellipse_height))"),
    ("a", "ew-1"), ("bb", "eh-1"), ("parity", "bb-2*floor(bb/2)"),
    ("ax", "8*a*a"), ("ay", "8*bb*bb"),
    ("dx", "4*bb*bb*(1-a)"), ("dy", "4*a*a*(1+parity)"),
    ("error", "dx+dy+a*a*parity"), ("x", "0"), ("y", "floor(eh/2)"),
)
X_STEP = (("x", "x+1"), ("dx", "dx+ay"), ("error", "error+dx"))
Y_STEP = (("y", "y+1"), ("dy", "dy+ax"), ("error", "error+dy"))
BOUNDARY = ("l+x", "r-x")
ROW = (
    ("index", "eh-1-row if row<middle else row"),
    ("top_y", "t+row if row<middle else b-eh+row"),
    ("bottom_y", "top_y+1"),
    ("top_y", "t+middle if row==middle else top_y"),
)


def regions(effect, width, height, progress):
    from .slideshow_rules import EFFECTS as IDS, RULES as EFFECT_RULES, QUANTIZATION, calculate
    number = EFFECT_RULES[IDS.index(effect)][3]["original"]
    bindings, loops, shapes, full, xor = RULES[number]
    values = dict(w=width, h=height, p=progress)
    for key, source in QUANTIZATION + bindings:
        values[key] = calculate(source, values)
    result = []

    def append(index):
        if index < len(loops):
            key, stop, step = loops[index]
            for value in range(0, int(calculate(stop, values)), int(calculate(step, values))):
                values[key] = value
                append(index+1)
            return
        result.extend(tuple(int(calculate(str(value), values)) for value in shape) for shape in shapes)
    append(0)
    return tuple(result), full, xor


def rectangles(arguments):
    """Half-open rows; degenerate corners use the normalized inset rectangle."""
    from .slideshow_rules import calculate
    values = dict(zip(("left", "top", "right", "bottom", "ellipse_width", "ellipse_height"), arguments))
    for key, source in INIT:
        values[key] = calculate(source, values)
    l, t, r, b, ew, eh = (int(values[key]) for key in ("l", "t", "r", "b", "ew", "eh"))
    if ew < 2 or eh < 2:
        yield min(l, r), min(t, b), max(l, r), max(t, b)
        return
    boundaries = [(0, 0)]*(eh+2)
    boundaries[int(values["y"])] = (l, r)
    while values["x"] <= ew//2:
        doubled = 2*values["error"]
        if doubled >= values["dx"]:
            for key, source in X_STEP:
                values[key] = calculate(source, values)
        if doubled <= values["dy"]:
            for key, source in Y_STEP:
                values[key] = calculate(source, values)
            boundaries[int(values["y"])] = tuple(int(calculate(source, values)) for source in BOUNDARY)
    values["middle"] = eh//2
    for row in range(eh):
        values["row"] = row
        for key, source in ROW:
            values[key] = calculate(source, values)
        x1, x2 = boundaries[int(values["index"])]
        yield x1, int(values["top_y"]), x2, int(values["bottom_y"])


def mask(effect, width, height, progress):
    import numpy as np
    shapes, full, xor = regions(effect, width, height, progress)
    result = np.full((height, width), full, dtype=np.bool_)
    for shape in shapes:
        for l, t, r, b in rectangles(shape):
            l, t, r, b = max(0, l), max(0, t), min(width, r), min(height, b)
            if l < r and t < b:
                if xor:
                    result[t:b, l:r] ^= True
                else:
                    result[t:b, l:r] = True
    return result


def player(language):
    from .slideshow_rules import RULES as EFFECT_RULES, QUANTIZATION, expression
    cpp = language == "cpp"
    output = [
        "inline std::vector<std::array<int,6>> transitionRoundedRegions(int id,double w,double h,double p){"
        if cpp else "function transitionRoundedRegions(id,w,h,p){",
        "switch(id){",
    ]
    ids, full_ids, xor_ids = [], [], []
    for index, (_, _, kind, params) in enumerate(EFFECT_RULES):
        if kind != "rounded":
            continue
        ids.append(index)
        bindings, loops, shapes, full, xor = RULES[params["original"]]
        if full:
            full_ids.append(index)
        if xor:
            xor_ids.append(index)
        output.append(f"case {index}: {{")
        for key, source in QUANTIZATION + bindings:
            output.append(("[[maybe_unused]] const double " if cpp else "const ") +
                          key+"="+expression(source, language)+";")
        output.append("std::vector<std::array<int,6>> result;" if cpp else "const result=[];")
        for key, stop, step in loops:
            output.append(f"for({'int' if cpp else 'let'} {key}=0;{key}<" +
                          expression(stop, language)+f";{key}+="+expression(step, language)+"){")
        for shape in shapes:
            sources = [expression(str(value), language) for value in shape]
            output.append("result.push_back({"+",".join("int("+s+")" for s in sources)+"});"
                          if cpp else "result.push(["+",".join(sources)+"]);")
        output.extend("}" for _ in loops)
        output.append("return result;}")
    output.append("default:return {};} }" if cpp else "default:return [];}}")
    for name, values in (("transitionHasRounded", ids), ("transitionRoundedFull", full_ids),
                         ("transitionRoundedXor", xor_ids)):
        output.append(f"inline bool {name}(int id){{" if cpp else f"function {name}(id){{")
        output.append("switch(id){"+ "".join(f"case {i}:" for i in values) +
                      "return true;default:return false;}}")
    output.append("inline std::vector<std::array<int,4>> transitionRoundedRectangles("
                  "double left,double top,double right,double bottom,double ellipse_width,double ellipse_height){"
                  if cpp else
                  "function transitionRoundedRectangles(left,top,right,bottom,ellipse_width,ellipse_height){")
    for key, source in INIT:
        output.append(("double " if cpp else "let ")+key+"="+expression(source, language)+";")
    output.append("if(ew<2||eh<2)return {{int(std::min(l,r)),int(std::min(t,b)),int(std::max(l,r)),int(std::max(t,b))}};"
                  if cpp else "if(ew<2||eh<2)return [[Math.min(l,r),Math.min(t,b),Math.max(l,r),Math.max(t,b)]];")
    output.append("std::vector<std::array<int,2>> boundaries(int(eh)+2);boundaries[int(y)]={int(l),int(r)};"
                  if cpp else "const boundaries=Array.from({length:eh+2},()=>[0,0]);boundaries[y]=[l,r];")
    output.append("while(x<="+expression("floor(ew/2)", language)+"){")
    output.append(("const double " if cpp else "const ")+"doubled=2*error;")
    for condition, steps, boundary in (("doubled>=dx", X_STEP, False), ("doubled<=dy", Y_STEP, True)):
        output.append("if("+condition+"){")
        for key, source in steps:
            output.append(key+"="+expression(source, language)+";")
        if boundary:
            sources = [expression(source, language) for source in BOUNDARY]
            output.append("boundaries[int(y)]={"+",".join("int("+s+")" for s in sources)+"};"
                          if cpp else "boundaries[y]=["+",".join(sources)+"];")
        output.append("}")
    output.append("}")
    output.append(("const double " if cpp else "const ")+"middle="+expression("floor(eh/2)", language)+";")
    output.append("std::vector<std::array<int,4>> result;for(int row=0;row<eh;++row){"
                  if cpp else "const result=[];for(let row=0;row<eh;++row){")
    declared = set()
    for key, source in ROW:
        output.append((("double " if cpp else "let ") if key not in declared else "") +
                      key+"="+expression(source, language)+";")
        declared.add(key)
    output.append("const auto edge=boundaries[int(index)];result.push_back({edge[0],int(top_y),edge[1],int(bottom_y)});"
                  if cpp else "const edge=boundaries[index];result.push([edge[0],top_y,edge[1],bottom_y]);")
    output.append("}return result;}")
    output.append(r"""
inline std::vector<unsigned char> transitionRoundedMask(int id,int w,int h,double p){
std::vector<unsigned char> mask(size_t(w)*h,transitionRoundedFull(id));const bool xored=transitionRoundedXor(id);
for(const auto& a:transitionRoundedRegions(id,w,h,p)){
for(const auto& rect:transitionRoundedRectangles(a[0],a[1],a[2],a[3],a[4],a[5])){
for(int y=std::max(0,rect[1]);y<std::min(h,rect[3]);++y){
for(int x=std::max(0,rect[0]);x<std::min(w,rect[2]);++x){
auto& pixel=mask[size_t(y)*w+x];if(xored)pixel^=1;else pixel=1;}
}}}return mask;}
""" if cpp else r"""
function transitionRoundedMask(id,w,h,p){
const mask=new Uint8Array(w*h);if(transitionRoundedFull(id))mask.fill(1);const xored=transitionRoundedXor(id);
for(const a of transitionRoundedRegions(id,w,h,p))
for(const rect of transitionRoundedRectangles(...a))
for(let y=Math.max(0,rect[1]);y<Math.min(h,rect[3]);++y)
for(let x=Math.max(0,rect[0]);x<Math.min(w,rect[2]);++x){
const pixel=y*w+x;if(xored)mask[pixel]^=1;else mask[pixel]=1;}return mask;}
""")
    return "\n".join(output)
