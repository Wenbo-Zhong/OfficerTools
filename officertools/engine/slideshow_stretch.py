"""Original StretchBlt rectangles and shared integer sampling.

Original calls are independently captured from three shipped binaries.
Sampling follows the separately verified COLORONCOLOR compatibility rule;
Windows GDI pixel acceptance still requires a Windows run.
"""
from .slideshow_curl import EFFECTS as CURL_EFFECTS, COPY_RULES as CURL_RULES

EFFECTS = (
    ("expand-from-right", "从右侧压缩展开", 1),
    ("expand-from-left", "从左侧压缩展开", 2),
    ("contract-to-left", "放大图像向左收缩", 7),
    ("contract-to-right", "放大图像向右收缩", 8),
    ("contract-to-middle", "放大图像向左右中央收缩", 9),
    ("expand-from-middle", "从左右中央压缩展开", 10),
    ("expand-from-sides", "从左右两边压缩展开", 13),
    ("build-towards-right", "向右逐步拼展", 16),
    ("build-towards-left", "向左逐步拼展", 17),
    ("expand-from-bottom", "从底部压缩展开", 18),
    ("expand-from-top", "从顶部压缩展开", 19),
    ("contract-to-top", "放大图像向顶部收缩", 24),
    ("contract-to-bottom", "放大图像向底部收缩", 25),
    ("contract-to-vertical-middle", "放大图像向上下中央收缩", 26),
    ("expand-from-vertical-middle", "从上下中央压缩展开", 27),
    ("expand-from-top-bottom", "从上下两边压缩展开", 30),
    ("build-towards-bottom", "向下逐步拼展", 33),
    ("build-towards-top", "向上逐步拼展", 34),
    ("expand-from-bottom-right", "从右下角压缩展开", 35),
    ("expand-from-top-right", "从右上角压缩展开", 36),
    ("expand-from-top-left", "从左上角压缩展开", 37),
    ("expand-from-bottom-left", "从左下角压缩展开", 38),
    ("contract-to-top-left", "放大图像向左上角收缩", 47),
    ("contract-to-bottom-left", "放大图像向左下角收缩", 48),
    ("contract-to-bottom-right", "放大图像向右下角收缩", 49),
    ("contract-to-top-right", "放大图像向右上角收缩", 50),
    ("contract-to-centre", "放大图像向中心收缩", 51),
    ("expand-from-centre", "从中心压缩展开", 52),
    ("expand-four-quarters", "四角压缩向中央展开", 56),
    ("push-squeeze-right", "向右推出并压缩旧图", 131),
    ("push-squeeze-left", "向左推出并压缩旧图", 132),
    ("push-squeeze-down", "向下推出并压缩旧图", 135),
    ("push-squeeze-up", "向上推出并压缩旧图", 136),
) + CURL_EFFECTS
FIELDS = ("old", "dx", "dy", "dw", "dh", "sx", "sy", "sw", "sh")
# Each command copies from a snapshot of the incoming image or outgoing frame.
# Zero source/destination extents are no-ops. Odd halves deliberately truncate.
RULES = {
    1: ((0, "w-x", 0, "x", "h", 0, 0, "w", "h"),),
    2: ((0, 0, 0, "x", "h", 0, 0, "w", "h"),),
    7: ((0, 0, 0, "2*w-x", "h", 0, 0, "x", "h"),),
    8: ((0, "x-w", 0, "2*w-x", "h", "w-x", 0, "x", "h"),),
    9: ((0, "x-w", 0, "3*w-2*x", "h", "floor((w-x)/2)", 0, "x", "h"),),
    10: ((0, "floor((w-x)/2)", 0, "x", "h", 0, 0, "w", "h"),),
    13: ((0, 0, 0, "floor(x/2)", "h", 0, 0, "floor(w/2)", "h"),
         (0, "w-floor(x/2)", 0, "floor(x/2)", "h", "floor(w/2)", 0, "floor(w/2)", "h")),
    16: ((0, 0, 0, "x", "h", 0, 0, "x", "h"),
         (0, "x", 0, "w-x", "h", "x", 0, "min(w-x,floor(w/10))", "h")),
    17: ((0, "w-x", 0, "x", "h", "w-x", 0, "x", "h"),
         (0, 0, 0, "w-x", "h", "max(w-x-floor(w/10),0)", 0,
          "w-x-max(w-x-floor(w/10),0)", "h")),
    18: ((0, 0, "h-y", "w", "y", 0, 0, "w", "h"),),
    19: ((0, 0, 0, "w", "y", 0, 0, "w", "h"),),
    24: ((0, 0, 0, "w", "2*h-y", 0, 0, "w", "y"),),
    25: ((0, 0, "y-h", "w", "2*h-y", 0, "h-y", "w", "y"),),
    26: ((0, 0, "y-h", "w", "3*h-2*y", 0, "floor((h-y)/2)", "w", "y"),),
    27: ((0, 0, "floor((h-y)/2)", "w", "y", 0, 0, "w", "h"),),
    30: ((0, 0, 0, "w", "floor(y/2)", 0, 0, "w", "floor(h/2)"),
         (0, 0, "h-floor(y/2)", "w", "floor(y/2)", 0, "floor(h/2)", "w", "floor(h/2)")),
    33: ((0, 0, 0, "w", "y", 0, 0, "w", "y"),
         (0, 0, "y", "w", "h-y", 0, "y", "w", "min(h-y,floor(h/10))")),
    34: ((0, 0, "h-y", "w", "y", 0, "h-y", "w", "y"),
         (0, 0, 0, "w", "h-y", 0, "max(h-y-floor(h/10),0)", "w",
          "h-y-max(h-y-floor(h/10),0)")),
    35: ((0, "w-x", "h-y", "x", "y", 0, 0, "w", "h"),),
    36: ((0, "w-x", 0, "x", "y", 0, 0, "w", "h"),),
    37: ((0, 0, 0, "x", "y", 0, 0, "w", "h"),),
    38: ((0, 0, "h-y", "x", "y", 0, 0, "w", "h"),),
    47: ((0, 0, 0, "2*w-x", "2*h-y", 0, 0, "x", "y"),),
    48: ((0, 0, "y-h", "2*w-x", "2*h-y", 0, "h-y", "x", "y"),),
    49: ((0, "x-w", "y-h", "2*w-x", "2*h-y", "w-x", "h-y", "x", "y"),),
    50: ((0, "x-w", 0, "2*w-x", "2*h-y", "w-x", 0, "x", "y"),),
    51: ((0, "x-w", "y-h", "3*w-2*x", "3*h-2*y",
          "floor((w-x)/2)", "floor((h-y)/2)", "x", "y"),),
    52: ((0, "floor((w-x)/2)", "floor((h-y)/2)", "x", "y", 0, 0, "w", "h"),),
    56: ((0, 0, 0, "floor(x/2)", "floor(y/2)", 0, 0, "floor(w/2)", "floor(h/2)"),
         (0, 0, "h-floor(y/2)", "floor(x/2)", "floor(y/2)", 0, "floor(h/2)",
          "floor(w/2)", "floor(h/2)"),
         (0, "w-floor(x/2)", "h-floor(y/2)", "floor(x/2)", "floor(y/2)",
          "floor(w/2)", "floor(h/2)", "floor(w/2)", "floor(h/2)"),
         (0, "w-floor(x/2)", 0, "floor(x/2)", "floor(y/2)", "floor(w/2)", 0,
          "floor(w/2)", "floor(h/2)")),
    131: ((1, "x", 0, "w-x", "h", 0, 0, "w", "h"),
          (0, 0, 0, "x", "h", "w-x", 0, "x", "h")),
    132: ((1, 0, 0, "w-x", "h", 0, 0, "w", "h"),
          (0, "w-x", 0, "x", "h", 0, 0, "x", "h")),
    135: ((1, 0, "y", "w", "h-y", 0, 0, "w", "h"),
          (0, 0, 0, "w", "y", 0, "h-y", "w", "y")),
    136: ((1, 0, 0, "w", "h-y", 0, 0, "w", "h"),
          (0, 0, "h-y", "w", "y", 0, 0, "w", "y")),
} | CURL_RULES
# Explicit parentheses keep the nested conditional's direction unambiguous.
SAMPLE = ("(min(s-1,floor((2*(n+1)*s+d)/(2*d))-1) if horizontal else "
          "floor((2*n*s+d)/(2*d))) if s>d else floor(((2*n+1)*s-1)/(2*d))")


def commands(effect, width, height, progress):
    from .slideshow_rules import EFFECTS as IDS, RULES as EFFECT_RULES, QUANTIZATION, calculate
    number = EFFECT_RULES[IDS.index(effect)][3]["original"]
    values = dict(w=width, h=height, p=progress)
    for key, source in QUANTIZATION:
        values[key] = calculate(source, values)
    return tuple(tuple(int(calculate(str(source), values)) for source in command)
                 for command in RULES[number])


def indices(source, destination, positions, horizontal):
    """Select integer source pixels; clipping does not restart the sampling phase."""
    import numpy as np
    from .slideshow_rules import calculate
    values = dict(s=source, d=destination, n=np.asarray(positions, dtype=np.int64),
                  horizontal=horizontal, floor=np.floor, min=np.minimum)
    return np.asarray(calculate(SAMPLE, values), dtype=np.int64)


def frame(before, after, effect, progress):
    import numpy as np
    from PIL import Image
    width, height = before.size
    output = np.array(before, copy=True)
    old, incoming = np.asarray(before), np.asarray(after)
    for previous, dx, dy, dw, dh, sx, sy, sw, sh in commands(effect, width, height, progress):
        if min(abs(dw), abs(dh), abs(sw), abs(sh)) <= 0:
            continue
        left, right = (max(0, dx), min(width, dx+dw)) if dw > 0 else (max(0, dx+dw+1), min(width, dx+1))
        top, bottom = (max(0, dy), min(height, dy+dh)) if dh > 0 else (max(0, dy+dh+1), min(height, dy+1))
        if left >= right or top >= bottom:
            continue
        xs = sx + (1 if sw > 0 else -1)*indices(abs(sw), abs(dw),
                                              (np.arange(left, right)-dx)*(1 if dw > 0 else -1), True)
        ys = sy + (1 if sh > 0 else -1)*indices(abs(sh), abs(dh),
                                              (np.arange(top, bottom)-dy)*(1 if dh > 0 else -1), False)
        source = old if previous else incoming
        valid_x = np.flatnonzero((xs >= 0)&(xs < width))
        valid_y = np.flatnonzero((ys >= 0)&(ys < height))
        output[top+valid_y[:, None], left+valid_x] = source[ys[valid_y, None], xs[valid_x]]
    from .slideshow_curl import reflect
    reflect(output, effect, progress)
    return Image.fromarray(output)


def player(language):
    from .slideshow_rules import RULES as EFFECT_RULES, QUANTIZATION, expression
    cpp = language == "cpp"
    declaration = "[[maybe_unused]] const double " if cpp else "const "
    output = [
        "struct TransitionStretch { int old,dx,dy,dw,dh,sx,sy,sw,sh; };\n"
        "inline std::vector<TransitionStretch> transitionStretches(int id,double w,double h,double p){"
        if cpp else "function transitionStretches(id,w,h,p){",
        "switch(id){",
    ]
    for index, (_, _, kind, params) in enumerate(EFFECT_RULES):
        if kind != "stretch":
            continue
        output.append(f"case {index}: {{")
        for key, source in QUANTIZATION:
            output.append(declaration + key + "=" + expression(source, language) + ";")
        commands = []
        for row in RULES[params["original"]]:
            fields = [expression(str(value), language) for value in row]
            if cpp:
                fields = ["int(" + value + ")" for value in fields]
            commands.append(("{" if cpp else "[") + ",".join(fields) + ("}" if cpp else "]"))
        output.append(("return {" if cpp else "return [") + ",".join(commands) + ("};}" if cpp else "];}"))
    output.append("default: " + ("return {};" if cpp else "return [];") + "}}")
    output.append("inline int transitionStretchSample(double s,double d,double n,bool horizontal){"
                  if cpp else "function transitionStretchSample(s,d,n,horizontal){")
    output.append("return " + expression(SAMPLE, language) + ";}")
    ids = [str(index) for index, (_, _, kind, _) in enumerate(EFFECT_RULES) if kind == "stretch"]
    output.append("inline bool transitionHasStretch(int id){" if cpp else "function transitionHasStretch(id){")
    output.append("switch(id){" + "".join(f"case {index}:" for index in ids) +
                  "return true;default:return false;}}")
    from .slideshow_curl import player as player_curl
    output.append(player_curl(language))
    if cpp:
        output.append(r"""
inline void transitionStretchPaint(int id,int w,int h,double p,unsigned char* output,int outputStride,
const unsigned char* before,int beforeStride,const unsigned char* incoming,int incomingStride,
int pixelStep=4,int channels=3){
for(const auto& area:transitionStretches(id,w,h,p)){
if(!area.dw||!area.dh||!area.sw||!area.sh)continue;
const int left=std::max(0,area.dw>0?area.dx:area.dx+area.dw+1),
top=std::max(0,area.dh>0?area.dy:area.dy+area.dh+1),
right=std::min(w,area.dw>0?area.dx+area.dw:area.dx+1),
bottom=std::min(h,area.dh>0?area.dy+area.dh:area.dy+1);
if(left>=right||top>=bottom)continue;
const auto* source=area.old?before:incoming;
const int stride=area.old?beforeStride:incomingStride;
std::vector<int> xs;xs.reserve(right-left);
for(int x=left;x<right;++x)xs.push_back(area.sx+(area.sw>0?1:-1)*
transitionStretchSample(std::abs(area.sw),std::abs(area.dw),(x-area.dx)*(area.dw>0?1:-1),true));
for(int y=top;y<bottom;++y){
const int sy=area.sy+(area.sh>0?1:-1)*
transitionStretchSample(std::abs(area.sh),std::abs(area.dh),(y-area.dy)*(area.dh>0?1:-1),false);
if(sy<0||sy>=h)continue;
auto* dst=output+std::ptrdiff_t(y)*outputStride+left*pixelStep;
const auto* src=source+std::ptrdiff_t(sy)*stride;
for(int sx:xs){if(sx>=0&&sx<w)
for(int channel=0;channel<channels;++channel)dst[channel]=src[sx*pixelStep+channel];
dst+=pixelStep;}
}}transitionCurlReflect(id,w,h,p,output,outputStride,pixelStep,channels);}
""")
    else:
        output.append(r"""
function transitionStretchPaint(id,w,h,p,output,before,incoming,pixelStep=4,channels=4){
for(const [old,dx,dy,dw,dh,sx,sy,sw,sh] of transitionStretches(id,w,h,p)){
if(!dw||!dh||!sw||!sh)continue;
const left=Math.max(0,dw>0?dx:dx+dw+1),top=Math.max(0,dh>0?dy:dy+dh+1),
right=Math.min(w,dw>0?dx+dw:dx+1),bottom=Math.min(h,dh>0?dy+dh:dy+1);
if(left>=right||top>=bottom)continue;
const source=old?before:incoming,xs=[];
for(let x=left;x<right;++x)xs.push(sx+(sw>0?1:-1)*
transitionStretchSample(Math.abs(sw),Math.abs(dw),(x-dx)*(dw>0?1:-1),true));
for(let y=top;y<bottom;++y){
const sourceY=sy+(sh>0?1:-1)*transitionStretchSample(Math.abs(sh),Math.abs(dh),(y-dy)*(dh>0?1:-1),false);
if(sourceY<0||sourceY>=h)continue;
const row=sourceY*w*pixelStep;
let dst=(y*w+left)*pixelStep;
for(const x of xs){if(x>=0&&x<w)
for(let channel=0;channel<channels;++channel)output[dst+channel]=source[row+x*pixelStep+channel];
dst+=pixelStep;}
}}transitionCurlReflect(id,w,h,p,output,pixelStep,channels);}
""")
    return "\n".join(output)
