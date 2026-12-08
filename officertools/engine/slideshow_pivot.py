"""Original four-corner pivot using fixed 16.16 inverse pixel coordinates."""

EFFECTS = (
    ("pivot-top-left", "以左上角为支点旋入", 120),
    ("pivot-bottom-left", "以左下角为支点旋入", 121),
    ("pivot-top-right", "以右上角为支点旋入", 122),
    ("pivot-bottom-right", "以右下角为支点旋入", 123),
)
# Trunc(65536*sin(n*pi/200)), verified against the shipped x87 instructions.
# Keeping integer coefficients avoids platform libm and rounding differences.
SINE = (
    0, 1029, 2058, 3087, 4115, 5141, 6167, 7191, 8213, 9234, 10252,
    11267, 12280, 13289, 14296, 15299, 16298, 17293, 18283, 19270, 20251,
    21228, 22199, 23165, 24125, 25079, 26027, 26969, 27903, 28831, 29752,
    30666, 31572, 32470, 33360, 34242, 35115, 35980, 36836, 37683, 38521,
    39349, 40167, 40975, 41774, 42562, 43339, 44106, 44862, 45607, 46340,
    47063, 47773, 48472, 49159, 49833, 50496, 51146, 51783, 52408, 53019,
    53618, 54203, 54775, 55333, 55878, 56409, 56926, 57429, 57918, 58393,
    58853, 59298, 59729, 60145, 60547, 60933, 61305, 61661, 62002, 62328,
    62638, 62933, 63213, 63477, 63725, 63957, 64174, 64375, 64560, 64729,
    64882, 65019, 65140, 65245, 65333, 65406, 65463, 65503, 65527, 65536,
)
COORDINATES = (
    ("xp", "x+1-ox"), ("yp", "h-y-oy"),
    ("qx", "floor((xp*cosine-yp*sine)/65536)"),
    ("qy", "floor((xp*sine+yp*cosine)/65536)"),
    ("sx", "qx-65536*floor((qx+32768)/65536)+ox"),
    ("sy", "qy-65536*floor((qy+32768)/65536)+oy"),
)


def parameters(number, width, height, progress):
    from .slideshow_rules import quantized_progress
    percent = quantized_progress(progress)
    return dict(
        ox=width if number in (122, 123) else -1,
        oy=height if number in (121, 123) else -1,
        cosine=SINE[percent],
        sine=SINE[100-percent]*(1 if number in (121, 122) else -1),
    )


def frame(before, after, effect, progress):
    import numpy as np
    from PIL import Image
    from .slideshow_rules import EFFECTS as ALL_EFFECTS, RULES
    number = RULES[ALL_EFFECTS.index(effect)][3]["original"]
    values = parameters(number, *before.size, progress)
    output = np.array(before, copy=True)
    incoming = np.asarray(after)
    xp = np.arange(before.width, dtype=np.int64)[None, :]+1-values["ox"]
    # Bound temporary coordinate arrays independently of image height.
    for start in range(0, before.height, 128):
        end = min(start+128, before.height)
        yp = before.height-np.arange(start, end, dtype=np.int64)[:, None]-values["oy"]
        qx = (xp*values["cosine"]-yp*values["sine"])//65536
        qy = (xp*values["sine"]+yp*values["cosine"])//65536
        sx = (qx+32768)%65536-32768+values["ox"]
        sy = (qy+32768)%65536-32768+values["oy"]
        visible = (sx >= 0)&(sx < before.width)&(sy >= 0)&(sy < before.height)
        output[start:end][visible] = incoming[before.height-1-sy[visible], sx[visible]]
    return Image.fromarray(output)


def player(language):
    from .slideshow_rules import RULES, expression
    cpp = language == "cpp"
    table = ",".join(map(str, SINE))
    output = [
        "inline constexpr int transitionPivotSine[101]={"+table+"};"
        if cpp else "const transitionPivotSine=["+table+"];",
        "inline int transitionPivotNumber(int id){switch(id){"
        if cpp else "function transitionPivotNumber(id){switch(id){",
    ]
    for identifier, (_, _, kind, params) in enumerate(RULES):
        if kind == "pivot":
            output.append(f"case {identifier}:return {params['original']};")
    output.append("default:return 0;}}")
    output.append(
        "inline void transitionPivotPaint(int id,int w,int h,double p,unsigned char* output,"
        "int outputStride,const unsigned char* incoming,int incomingStride,int pixelStep,int channels){"
        if cpp else "function transitionPivotPaint(id,w,h,p,output,incoming,pixelStep,channels){")
    output.append(
        "const int number=transitionPivotNumber(id),percent=transitionQuantizedProgress(p);"
        "const double ox=number==122||number==123?w:-1,oy=number==121||number==123?h:-1,"
        "cosine=transitionPivotSine[percent],sine=transitionPivotSine[100-percent]*"
        "(number==121||number==122?1:-1);"
        if cpp else "const number=transitionPivotNumber(id),percent=transitionQuantizedProgress(p),"
        "ox=number===122||number===123?w:-1,oy=number===121||number===123?h:-1,"
        "cosine=transitionPivotSine[percent],sine=transitionPivotSine[100-percent]*"
        "(number===121||number===122?1:-1);")
    output.append("for(int y=0;y<h;++y)for(int x=0;x<w;++x){"
                  if cpp else "for(let y=0;y<h;++y)for(let x=0;x<w;++x){")
    for key, source in COORDINATES:
        output.append(("const double " if cpp else "const ")+key+"="+expression(source, language)+";")
    output.append("if(sx>=0&&sx<w&&sy>=0&&sy<h){")
    output.append(
        "auto* dst=output+std::ptrdiff_t(y)*outputStride+x*pixelStep;"
        "const auto* src=incoming+std::ptrdiff_t(h-1-sy)*incomingStride+int(sx)*pixelStep;"
        "for(int c=0;c<channels;++c)dst[c]=src[c];"
        if cpp else "const dst=(y*w+x)*pixelStep,src=((h-1-sy)*w+sx)*pixelStep;"
        "for(let c=0;c<channels;++c)output[dst+c]=incoming[src+c];")
    output.append("}}}")
    return "\n".join(output)
