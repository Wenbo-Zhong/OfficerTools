"""Original rotating and sweep polygon rules on the integer percent lattice."""
import math

EFFECTS = (
    ("sweep-clockwise", "顺时针扫掠", 144),
    ("sweep-anticlockwise", "逆时针扫掠", 145),
    ("rotating-box", "旋转矩形展开", 150),
    ("rotating-star", "旋转星形展开", 151),
    ("spiral-box", "螺旋矩形展开", 152),
)
# Fixed binary64 quarter-cycle samples; no platform libm recalculation.
SINE = (
    0.0, 0.06279051952931337, 0.12533323356430426, 0.1873813145857246,
    0.2486898871648548, 0.3090169943749474, 0.3681245526846779, 0.42577929156507266,
    0.4817536741017153, 0.5358267949789967, 0.5877852522924731, 0.6374239897486896,
    0.6845471059286886, 0.7289686274214116, 0.7705132427757893, 0.8090169943749473,
    0.8443279255020151, 0.8763066800438637, 0.9048270524660196, 0.9297764858882513,
    0.9510565162951535, 0.9685831611286311, 0.9822872507286886, 0.9921147013144778,
    0.9980267284282716, 1.0,
)
TRIG = tuple(
    ((SINE[25-i], SINE[i]), (-SINE[i], SINE[25-i]),
     (-SINE[25-i], -SINE[i]), (SINE[i], -SINE[25-i]))[quadrant]
    for quadrant in range(4) for i in range(25)
)
BINDINGS = (("mw", "floor(w/2)"), ("mh", "floor(h/2)"),
            ("mx", "floor(x/2)"), ("my", "floor(y/2)"))
BOX = (("mw-mx", "mh-my"), ("mw+mx", "mh-my"),
       ("mw+mx", "mh+my"), ("mw-mx", "mh+my"))
STAR = (("mw-2*x", "mh"), ("mw-mx", "mh-my"), ("mw", "mh-2*y"), ("mw+mx", "mh-my"),
        ("mw+2*x", "mh"), ("mw+mx", "mh+my"), ("mw", "mh+2*y"), ("mw-mx", "mh+my"))
ROTATE = ("round_even((px-ox)*cosine-(py-oy)*sine)+ox",
          "round_even((px-ox)*sine+(py-oy)*cosine)+oy")
SWEEP = ("mw+round_even(radius*sine*direction)", "mh-round_even(radius*cosine)")
ROUND_EVEN = ("floor(v) if v-floor(v)<0.5 else ceil(v) if v-floor(v)>0.5 "
              "else 2*floor((floor(v)+1)/2)")


def polygons(number, width, height, progress, parity=0):
    from .slideshow_rules import QUANTIZATION, calculate
    values = dict(w=width, h=height, p=progress)
    for key, source in QUANTIZATION+BINDINGS:
        values[key] = calculate(source, values)
    percent = int(values["percent"])
    if number in (144, 145):
        points = [(values["mw"], values["mh"])]
        values["radius"] = math.ceil(math.hypot(values["mw"], values["mh"]))
        values["direction"] = 1 if number == 144 else -1
        for cosine, sine in TRIG[:percent]:
            values.update(cosine=cosine, sine=sine)
            points.append(tuple(int(calculate(source, values)) for source in SWEEP))
    else:
        cosine, sine = TRIG[percent % 100]
        values.update(ox=values["x"] if number == 152 else values["mw"],
                      oy=values["y"] if number == 152 else values["mh"],
                      cosine=cosine, sine=-sine if parity else sine)
        points = []
        for px, py in STAR if number == 151 else BOX:
            values.update(px=calculate(px, values), py=calculate(py, values))
            points.append(tuple(int(calculate(source, values)) for source in ROTATE))
    return (tuple(points),), False, False


def player(language):
    from .slideshow_rules import QUANTIZATION, RULES, expression
    cpp = language == "cpp"
    table = ",".join(("{" if cpp else "[")+repr(c)+","+repr(s)+("}" if cpp else "]") for c, s in TRIG)
    output = [
        "inline constexpr double transitionRotationTrig[100][2]={"+table+"};"
        if cpp else "const transitionRotationTrig=["+table+"];",
        "inline int transitionRoundEven(double v){return "+expression(ROUND_EVEN, language)+";}"
        if cpp else "function transitionRoundEven(v){return "+expression(ROUND_EVEN, language)+";}",
        "inline std::vector<std::vector<TransitionPoint>> transitionRotatingPolygons("
        "int number,double w,double h,double p,int parity){"
        if cpp else "function transitionRotatingPolygons(number,w,h,p,parity){",
    ]
    for key, source in QUANTIZATION+BINDINGS:
        output.append(("[[maybe_unused]] const double " if cpp else "const ")+
                      key+"="+expression(source, language)+";")
    output.append("std::vector<TransitionPoint> points;" if cpp else "const points=[];")
    output.append("if(number==144||number==145){")
    output.append("points.push_back({int(mw),int(mh)});" if cpp else "points.push([mw,mh]);")
    output.append(("const double " if cpp else "const ")+
                  "radius="+expression("ceil(sqrt(mw*mw+mh*mh))", language)+
                  ",direction=number==144?1:-1;")
    output.append("for(int i=0;i<percent;++i){" if cpp else "for(let i=0;i<percent;++i){")
    output.append("const double cosine=transitionRotationTrig[i][0],sine=transitionRotationTrig[i][1];"
                  if cpp else "const [cosine,sine]=transitionRotationTrig[i];")
    sources = [expression(source, language) for source in SWEEP]
    output.append("points.push_back({int("+sources[0]+"),int("+sources[1]+")});"
                  if cpp else "points.push(["+",".join(sources)+"]);")
    output.append("}}else{")
    output.append("const double cosine=transitionRotationTrig[int(percent)%100][0],"
                  "sine=transitionRotationTrig[int(percent)%100][1]*(parity?-1:1),"
                  "ox=number==152?x:mw,oy=number==152?y:mh;"
                  if cpp else "const cosine=transitionRotationTrig[percent%100][0],"
                  "sine=transitionRotationTrig[percent%100][1]*(parity?-1:1),"
                  "ox=number==152?x:mw,oy=number==152?y:mh;")
    for condition, points in (("number==151", STAR), ("true", BOX)):
        output.append("if("+condition+"){" if condition != "true" else "else{")
        for px, py in points:
            output.append("{"+("const double " if cpp else "const ")+
                          "px="+expression(px, language)+",py="+expression(py, language)+";")
            sources = [expression(source, language) for source in ROTATE]
            output.append("points.push_back({int("+sources[0]+"),int("+sources[1]+")});}"
                          if cpp else "points.push(["+",".join(sources)+"]);}")
        output.append("}")
    output.append("}return {points};}" if cpp else "}return [points];}")
    ids = [i for i, (_, _, _, params) in enumerate(RULES)
           if params.get("rotation") and params["original"] in (150, 151, 152)]
    output.append("inline bool transitionUsesHandleDirection(int id){" if cpp else "function transitionUsesHandleDirection(id){")
    output.append("switch(id){"+ "".join(f"case {i}:" for i in ids) +"return true;default:return false;}}")
    return "\n".join(output)
