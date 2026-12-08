"""Original unroll rectangles and integer reflect bands."""

EFFECTS = (
    ("unroll-left", "从左侧卷页展开", 14),
    ("unroll-right", "从右侧卷页展开", 15),
    ("unroll-top", "从顶部卷页展开", 31),
    ("unroll-bottom", "从底部卷页展开", 32),
)
NX = "x if floor(w/10)>x else floor((w-x)/2) if 2*floor(w/10)>w-x else floor(w/10)"
NY = "y if floor(h/10)>y else floor((h-y)/2) if 2*floor(h/10)>h-y else floor(h/10)"
COPY_RULES = {
    14: ((0, f"x+({NX})-1", 0, f"-({NX})", "h", f"x+({NX})", 0, NX, "h"),
         (0, 0, 0, "x", "h", 0, 0, "x", "h")),
    15: ((0, "w-x-1", 0, f"-({NX})", "h", f"w-x-2*({NX})-1", 0, NX, "h"),
         (0, "w-x", 0, "x", "h", "w-x", 0, "x", "h")),
    31: ((0, 0, f"y+({NY})-1", "w", f"-({NY})", 0, f"y+({NY})", "w", NY),
         (0, 0, 0, "w", "y", 0, 0, "w", "y")),
    32: ((0, 0, "h-y-1", "w", f"-({NY})", 0, f"h-y-2*({NY})-1", "w", NY),
         (0, 0, "h-y", "w", "y", 0, "h-y", "w", "y")),
}
BAND_RULES = {
    14: (0, "x", NX),
    15: (0, f"w-x-({NX})", NX),
    31: (1, "y", NY),
    32: (1, f"h-y-({NY})", NY),
}
DELTA_BINDINGS = (
    ("middle", "floor(n/2)"),
    ("jump", "1 if middle<64 else floor(middle/64)"),
    ("step", "floor(64/middle) if middle<64 else 1"),
    ("count", "floor(i/jump)"),
    ("positive", "min(count,floor((middle-1)/jump))"),
)
DELTA = ("-64+step*((i if i<=middle else 2*middle-i) if middle<64 else 2*positive-count) "
         "if vertical==0 else -64+step*(2*positive-count)")


def band(effect, width, height, progress):
    from .slideshow_rules import EFFECTS as ALL_EFFECTS, RULES, QUANTIZATION, calculate
    number = RULES[ALL_EFFECTS.index(effect)][3]["original"]
    if number not in BAND_RULES:
        return 0, 0, 0
    values = dict(w=width, h=height, p=progress)
    for key, source in QUANTIZATION:
        values[key] = calculate(source, values)
    return tuple(int(calculate(str(source), values)) for source in BAND_RULES[number])


def reflect(output, effect, progress):
    from .slideshow_rules import calculate
    vertical, pos, size = band(effect, output.shape[1], output.shape[0], progress)
    if size < 2:
        return
    for index in range(size):
        values = dict(n=size, i=index, vertical=vertical)
        for key, source in DELTA_BINDINGS:
            values[key] = calculate(source, values)
        delta = int(calculate(DELTA, values))
        pixels = (output[pos+size-1-index, :, :3] if vertical else
                  output[:, pos+index, :3])
        # Original reflect changes RGB only, with integer saturation.
        pixels[:] = (pixels.astype("int16")+delta).clip(0, 255)


def player(language):
    from .slideshow_rules import RULES, QUANTIZATION, expression
    cpp = language == "cpp"
    output = ["inline void transitionCurlReflect(int id,int w,int h,double p,"
              "unsigned char* output,int stride,int pixelStep,int channels){"
              if cpp else "function transitionCurlReflect(id,w,h,p,output,pixelStep,channels){",
              "int vertical=0,pos=0,n=0;" if cpp else "let vertical=0,pos=0,n=0;",
              "switch(id){"]
    for identifier, (_, _, _, params) in enumerate(RULES):
        if params.get("original") not in BAND_RULES:
            continue
        output.append(f"case {identifier}:{{")
        for key, source in QUANTIZATION:
            output.append(("[[maybe_unused]] const double " if cpp else "const ")+
                          key+"="+expression(source, language)+";")
        for key, source in zip(("vertical", "pos", "n"), BAND_RULES[params["original"]]):
            translated = expression(str(source), language)
            output.append(key+"="+("int("+translated+")" if cpp else translated)+";")
        output.append("break;}")
    output.append("default:return;}if(n<2)return;")
    output.append("for(int i=0;i<n;++i){" if cpp else "for(let i=0;i<n;++i){")
    for key, source in DELTA_BINDINGS:
        output.append(("const double " if cpp else "const ")+key+"="+expression(source, language)+";")
    output.append(("const int delta=int(" if cpp else "const delta=")+
                  expression(DELTA, language)+(");" if cpp else ";"))
    output.append("for(int j=0;j<(vertical?w:h);++j){"
                  if cpp else "for(let j=0;j<(vertical?w:h);++j){")
    output.append(
        "auto* dst=output+std::ptrdiff_t(vertical?pos+n-1-i:j)*stride+(vertical?j:pos+i)*pixelStep;"
        "for(int c=0;c<std::min(channels,3);++c)dst[c]=std::clamp(int(dst[c])+delta,0,255);"
        if cpp else "const at=((vertical?pos+n-1-i:j)*w+(vertical?j:pos+i))*pixelStep;"
        "for(let c=0;c<Math.min(channels,3);++c)output[at+c]=Math.max(0,Math.min(255,output[at+c]+delta));")
    output.append("}}}")
    return "\n".join(output)
