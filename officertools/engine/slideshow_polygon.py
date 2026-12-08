"""Original polygon vertices, winding pixels and region composition.

Numeric rules generate Python, JavaScript and C++ from one definition.
Compatibility pixels are independently checked against Wine scan conversion;
Windows GDI acceptance remains a separate platform check.
"""
EFFECTS = (
    ("diagonal-from-top-left", "斜线从左上展开", 110),
    ("diagonal-from-top-right", "斜线从右上展开", 111),
    ("diagonal-from-bottom-left", "斜线从左下展开", 112),
    ("diagonal-from-bottom-right", "斜线从右下展开", 113),
    ("diagonal-sweep-anticlockwise", "对角线逆时针展开", 114),
    ("diagonal-sweep-clockwise", "对角线顺时针展开", 115),
    ("starburst-clockwise", "中心星形顺时针展开", 116),
    ("starburst-anticlockwise", "中心星形逆时针展开", 117),
    ("triangular-shred", "三角形碎片展开", 118),
    ("v-from-left", "V 形从左展开", 154),
    ("v-from-right", "V 形从右展开", 155),
    ("v-from-top", "V 形从上展开", 156),
    ("v-from-bottom", "V 形从下展开", 157),
    ("bow-tie-horizontal", "水平蝴蝶结展开", 158),
    ("bow-tie-vertical", "垂直蝴蝶结展开", 159),
    ("diagonal-cross-in", "对角十字向内展开", 160),
    ("diagonal-cross-out", "对角十字向外展开", 161),
    ("zigzag-horizontal", "水平锯齿展开", 162),
    ("zigzag-vertical", "垂直锯齿展开", 163),
    ("diamond-shred", "菱形碎片展开", 164),
    ("reveal-diamond", "菱形展开", 165),
    ("close-diamond", "菱形收缩", 166),
    ("diagonal-box-out", "对角框向外展开", 167),
)
HALVES = (("mw", "floor(w/2)"), ("mh", "floor(h/2)"))
CROSS = (
    ((0, "mh-my"), ("mx", "mh"), (0, "mh+my")),
    (("w", "mh-my"), ("w-mx", "mh"), ("w", "mh+my")),
    (("mw-mx", 0), ("mw", "my"), ("mw+mx", 0)),
    (("mw-mx", "h"), ("mw", "h-my"), ("mw+mx", "h")),
)
# bindings, outer loops, polygons, vertex-loop count, initial full rectangle, XOR
RULES = {
    110: ((), (), (((0, 0), ("2*x", 0), (0, "2*y")),), 0, False, False),
    111: ((), (), ((("w", 0), ("w-2*x", 0), ("w", "2*y")),), 0, False, False),
    112: ((), (), (((0, "h"), ("2*x", "h"), (0, "h-2*y")),), 0, False, False),
    113: ((), (), ((("w", "h"), ("w-2*x", "h"), ("w", "h-2*y")),), 0, False, False),
    114: ((), (), (((0, "h"), (0, 0), ("x", "h")),
                   (("w", "h"), ("w", 0), ("w-x", 0))), 0, False, False),
    115: ((), (), ((("w", 0), (0, 0), ("w", "y")),
                   (("w", "h"), (0, "h"), (0, "h-y"))), 0, False, False),
    116: (HALVES, (), ((("mw", "mh"), (0, 0), ("x", 0)),
                       (("mw", "mh"), (0, "h"), (0, "h-y")),
                       (("mw", "mh"), ("w", "h"), ("w-x", "h")),
                       (("mw", "mh"), ("w", 0), ("w", "y"))), 0, False, False),
    117: (HALVES, (), ((("mw", "mh"), (0, 0), (0, "y")),
                       (("mw", "mh"), (0, "h"), ("x", "h")),
                       (("mw", "mh"), ("w", "h"), ("w", "h-y")),
                       (("mw", "mh"), ("w", 0), ("w-x", 0))), 0, False, False),
    118: ((("sw", "floor(w/10)+1"), ("sh", "floor(h/10)+1"),
           ("dw", "floor((sw*percent+25)/50)"), ("dh", "floor((sh*percent+25)/50)")),
          (("i", "w", "2*sw"), ("j", "h+sh", "2*sh")),
          ((("i+sw-dw", "j+sh-dh"), ("i+sw", "j+sh+dh"), ("i+sw+dw", "j+sh-dh")),),
          0, False, False),
    154: (HALVES, (), (((0, "mh-y"), ("2*x", "mh"), (0, "mh+y")),), 0, False, False),
    155: (HALVES, (), ((("w", "mh-y"), ("w-2*x", "mh"), ("w", "mh+y")),), 0, False, False),
    156: (HALVES, (), ((("mw-x", 0), ("mw", "2*y"), ("mw+x", 0)),), 0, False, False),
    157: (HALVES, (), ((("mw-x", "h"), ("mw", "h-2*y"), ("mw+x", "h")),), 0, False, False),
    158: (HALVES, (), (((0, "mh-y"), ("x", "mh"), (0, "mh+y")),
                       (("w", "mh-y"), ("w-x", "mh"), ("w", "mh+y"))), 0, False, False),
    159: (HALVES, (), ((("mw-x", 0), ("mw", "2*y"), ("mw+x", 0)),
                       (("mw-x", "h"), ("mw", "h-2*y"), ("mw+x", "h"))), 0, False, False),
    160: (HALVES + (("mx", "floor(x/2)"), ("my", "floor(y/2)")), (), CROSS, 0, False, False),
    161: (HALVES + (("mx", "floor((w-x)/2)"), ("my", "floor((h-y)/2)")), (), CROSS, 0, True, True),
    162: (HALVES + (("sw", "floor(w/10)"), ("sh", "floor(h/10)"),
                    ("my", "floor(y/2)+floor((sh*percent+50)/100)")),
          (), ((("(i if i<12 else 23-i)*sw",
                 "mh+(sh if 2*floor((i if i<12 else 23-i)/2)==(i if i<12 else 23-i) else -sh)+(-my if i<12 else my)"),),),
          24, False, False),
    163: (HALVES + (("sw", "floor(w/10)"), ("sh", "floor(h/10)"),
                    ("mx", "floor(x/2)+floor((sw*percent+50)/100)")),
          (), ((("mw+(sw if 2*floor((i if i<12 else 23-i)/2)==(i if i<12 else 23-i) else -sw)+(-mx if i<12 else mx)",
                 "(i if i<12 else 23-i)*sh"),),), 24, False, False),
    164: ((("s", "floor(min(w,h)/10)+1"), ("d", "floor((s*percent+25)/50)")),
          (("i", "w", "2*s"), ("j", "h", "2*s")),
          ((("i+s-d", "j+s"), ("i+s", "j+s-d"),
            ("i+s+d", "j+s"), ("i+s", "j+s+d")),), 0, False, False),
    165: (HALVES, (), ((("mw-x", "mh"), ("mw", "mh-y"), ("mw+x", "mh"), ("mw", "mh+y")),),
          0, False, False),
    166: (HALVES, (), ((("x-mw", "mh"), ("mw", "y-mh"), ("3*mw-x", "mh"), ("mw", "3*mh-y")),),
          0, True, True),
    167: (HALVES + (("mx", "floor(x/2)"), ("my", "floor(y/2)")), (),
          ((("-mx", "mh"), ("mw", "-my"), ("2*mw+mx", "mh"), ("mw", "2*mh+my")),
           (("mx", "mh"), ("mw", "my"), ("2*mw-mx", "mh"), ("mw", "2*mh-my"))),
          0, False, True),
}
EDGE_X = "x1+ceil((x2-x1)*(row-y1)/(y2-y1))"


def polygons(effect, width, height, progress, parity=0):
    from .slideshow_rules import EFFECTS as IDS, RULES as EFFECT_RULES, QUANTIZATION, calculate
    number = EFFECT_RULES[IDS.index(effect)][3]["original"]
    if EFFECT_RULES[IDS.index(effect)][3].get("rotation"):
        from .slideshow_rotation import polygons as rotating_polygons
        return rotating_polygons(number, width, height, progress, parity)
    bindings, loops, shapes, vertices, full, xor = RULES[number]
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
        for shape in shapes:
            points = []
            for i in range(vertices or 1):
                if vertices:
                    values["i"] = i
                points.extend(tuple(int(calculate(str(source), values)) for source in point)
                              for point in shape)
            result.append(tuple(points))
    append(0)
    return tuple(result), full, xor


def spans(points, width, height):
    """Half-open scanlines; nonzero winding also handles self-intersections."""
    from .slideshow_rules import calculate
    edges = []
    for (x1, y1), (x2, y2) in zip(points, points[1:]+points[:1]):
        if y1 == y2:
            continue
        direction = 1 if y2 > y1 else -1
        if y2 < y1:
            x1, x2, y1, y2 = x2, x1, y2, y1
        edges.append((x1, x2, y1, y2, direction))
    if not edges:
        return
    for row in range(max(0, min(edge[2] for edge in edges)),
                     min(height, max(edge[3] for edge in edges))):
        crossings = []
        for x1, x2, y1, y2, direction in edges:
            if y1 <= row < y2:
                x = calculate(EDGE_X, dict(x1=x1, x2=x2, y1=y1, y2=y2, row=row))
                crossings.append((int(x), direction))
        crossings.sort()
        winding, left = 0, 0
        for x, direction in crossings:
            previous, winding = winding, winding+direction
            if previous == 0 and winding != 0:
                left = x
            elif previous != 0 and winding == 0 and max(0, left) < min(width, x):
                yield row, max(0, left), min(width, x)


def mask(effect, width, height, progress, parity=0):
    import numpy as np
    shapes, full, xor = polygons(effect, width, height, progress, parity)
    result = np.full((height, width), full, dtype=np.bool_)
    for points in shapes:
        for row, left, right in spans(points, width, height):
            if xor:
                result[row, left:right] ^= True
            else:
                result[row, left:right] = True
    return result


def player(language):
    from .slideshow_rules import RULES as EFFECT_RULES, QUANTIZATION, expression
    cpp = language == "cpp"
    declaration = "[[maybe_unused]] const double " if cpp else "const "
    output = [
        "struct TransitionPoint{int x,y;};" if cpp else "",
    ]
    from .slideshow_rotation import player as rotation_player
    output.append(rotation_player(language))
    output.extend([
        "inline std::vector<std::vector<TransitionPoint>> transitionPolygons(int id,double w,double h,double p,int parity=0){"
        if cpp else "function transitionPolygons(id,w,h,p,parity=0){",
        "switch(id){",
    ])
    ids, full_ids, xor_ids = [], [], []
    for index, (_, _, kind, params) in enumerate(EFFECT_RULES):
        if kind != "polygon":
            continue
        ids.append(index)
        if params.get("rotation"):
            output.append(f"case {index}: return transitionRotatingPolygons({params['original']},w,h,p,parity);")
            continue
        bindings, loops, shapes, vertices, full, xor = RULES[params["original"]]
        if full:
            full_ids.append(index)
        if xor:
            xor_ids.append(index)
        output.append(f"case {index}: {{")
        for key, source in QUANTIZATION + bindings:
            output.append(declaration + key + "=" + expression(source, language) + ";")
        output.append("std::vector<std::vector<TransitionPoint>> result;" if cpp else "const result=[];")
        for key, stop, step in loops:
            output.append(f"for({'int' if cpp else 'let'} {key}=0;{key}<" +
                          expression(stop, language) + f";{key}+=" + expression(step, language) + "){")
        for shape in shapes:
            output.append("{std::vector<TransitionPoint> points;" if cpp else "{const points=[];")
            if vertices:
                output.append(f"for({'int' if cpp else 'let'} i=0;i<{vertices};++i){{")
            for point in shape:
                coordinates = [expression(str(value), language) for value in point]
                if cpp:
                    output.append("points.push_back({" + ",".join("int("+v+")" for v in coordinates) + "});")
                else:
                    output.append("points.push([" + ",".join(coordinates) + "]);")
            if vertices:
                output.append("}")
            output.append("result.push_back(std::move(points));}" if cpp else "result.push(points);}")
        output.extend("}" for _ in loops)
        output.append("return result;}")
    output.append("default:return {};} }" if cpp else "default:return [];}}")
    for name, values in (("transitionHasPolygon", ids), ("transitionPolygonFull", full_ids),
                         ("transitionPolygonXor", xor_ids)):
        output.append(f"inline bool {name}(int id){{" if cpp else f"function {name}(id){{")
        output.append("switch(id){" + "".join(f"case {i}:" for i in values) +
                      "return true;default:return false;}}")
    output.append("inline int transitionPolygonEdge(double x1,double x2,double y1,double y2,double row){"
                  if cpp else "function transitionPolygonEdge(x1,x2,y1,y2,row){")
    output.append("return " + expression(EDGE_X, language) + ";}")
    if cpp:
        output.append(r"""
inline std::vector<unsigned char> transitionPolygonMask(int id,int w,int h,double p,int parity=0){
std::vector<unsigned char> mask(size_t(w)*h,transitionPolygonFull(id));
const bool xored=transitionPolygonXor(id);
for(const auto& points:transitionPolygons(id,w,h,p,parity)){
struct Edge{int x1,x2,y1,y2,direction;};std::vector<Edge> edges;
int first=h,last=0;
for(size_t i=0;i<points.size();++i){
auto a=points[i],b=points[(i+1)%points.size()];if(a.y==b.y)continue;
int direction=b.y>a.y?1:-1;if(b.y<a.y)std::swap(a,b);
edges.push_back({a.x,b.x,a.y,b.y,direction});first=std::min(first,a.y);last=std::max(last,b.y);}
for(int row=std::max(0,first);row<std::min(h,last);++row){
std::vector<std::pair<int,int>> crossings;
for(const auto& edge:edges)if(edge.y1<=row&&row<edge.y2)
crossings.emplace_back(transitionPolygonEdge(edge.x1,edge.x2,edge.y1,edge.y2,row),edge.direction);
std::sort(crossings.begin(),crossings.end());int winding=0,left=0;
for(const auto& cross:crossings){int previous=winding;winding+=cross.second;
if(!previous&&winding)left=cross.first;
else if(previous&&!winding)for(int x=std::max(0,left);x<std::min(w,cross.first);++x){
auto& pixel=mask[size_t(row)*w+x];if(xored)pixel^=1;else pixel=1;}
}}}return mask;}
""")
    else:
        output.append(r"""
function transitionPolygonMask(id,w,h,p,parity=0){
const mask=new Uint8Array(w*h);if(transitionPolygonFull(id))mask.fill(1);
const xored=transitionPolygonXor(id);
for(const points of transitionPolygons(id,w,h,p,parity)){
const edges=[];let first=h,last=0;
for(let i=0;i<points.length;++i){
let [x1,y1]=points[i],[x2,y2]=points[(i+1)%points.length];if(y1===y2)continue;
const direction=y2>y1?1:-1;if(y2<y1){[x1,x2]=[x2,x1];[y1,y2]=[y2,y1];}
edges.push([x1,x2,y1,y2,direction]);first=Math.min(first,y1);last=Math.max(last,y2);}
for(let row=Math.max(0,first);row<Math.min(h,last);++row){
const crossings=[];
for(const [x1,x2,y1,y2,direction] of edges)if(y1<=row&&row<y2)
crossings.push([transitionPolygonEdge(x1,x2,y1,y2,row),direction]);
crossings.sort((a,b)=>a[0]-b[0]||a[1]-b[1]);let winding=0,left=0;
for(const [x,direction] of crossings){const previous=winding;winding+=direction;
if(!previous&&winding)left=x;
else if(previous&&!winding)for(let n=Math.max(0,left);n<Math.min(w,x);++n){
const pixel=row*w+n;if(xored)mask[pixel]^=1;else mask[pixel]=1;}
}}}return mask;}
""")
    return "\n".join(output)
