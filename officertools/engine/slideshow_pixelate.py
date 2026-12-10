"""Original effect 168: local integer blend followed by cumulative StretchBlt.

Step mode draws once per changed setter percentage, including reverse calls.
Duration mode samples a defined continuous 1% trajectory, replaying on seek.
Only the original and current frame are retained; discarded callbacks do not
produce Pillow images. Windows GDI acceptance remains a separate check.
"""

GEOMETRY = (
    ("factor", "180-floor((82*(percent if percent<=50 else 100-percent)+25)/50)"),
    ("gx", "x if percent<=50 else w-x"),
    ("gy", "y if percent<=50 else h-y"),
    ("sx", "floor((gx*factor+50)/100)"),
    ("sy", "floor((gy*factor+50)/100)"),
    ("sw", "max(w-2*sx,2)"),
    ("sh", "max(h-2*sy,2)"),
    ("dx", "-2*sx"),
    ("dy", "-2*sy"),
    ("dw", "w+4*sx"),
    ("dh", "h+4*sy"),
    ("weight", "floor((256*(percent-40)*5+50)/100) if percent>=41 else 0"),
)
ERROR = "像素化转场要求画布宽、高均至少为 4 像素，请调整输出或预览尺寸。"


def validate_size(size):
    if min(size) < 4:
        raise ValueError(ERROR)


def geometry(size, progress):
    from .slideshow_rules import QUANTIZATION, calculate
    values = dict(w=size[0], h=size[1], p=progress)
    for key, source in QUANTIZATION + GEOMETRY:
        values[key] = int(calculate(source, values))
    return values


def draw(current, incoming, progress):
    """One forced original effect call; repeated percentages deliberately draw."""
    import numpy as np
    from .slideshow_stretch import indices
    height, width = current.shape[:2]
    area = geometry((width, height), progress)
    percent = area["percent"]
    if percent == 100:
        current[:] = incoming
        return
    if percent == 0:
        return
    sx, sy, sw, sh = (area[key] for key in ("sx", "sy", "sw", "sh"))
    if 41 <= percent <= 59:
        if sx < 0 or sy < 0 or sx + sw > width or sy + sh > height:
            raise ValueError(ERROR)
        old = current[sy:sy+sh, sx:sx+sw, :3].astype(np.int32)
        new = incoming[sy:sy+sh, sx:sx+sw, :3].astype(np.int32)
        current[sy:sy+sh, sx:sx+sw, :3] = old + (new-old)*area["weight"]//256
    source = current if percent <= 59 else incoming
    xs = sx + indices(sw, area["dw"], np.arange(width)-area["dx"], True)
    ys = sy + indices(sh, area["dh"], np.arange(height)-area["dy"], False)
    valid_x, valid_y = np.flatnonzero((xs >= 0)&(xs < width)), np.flatnonzero((ys >= 0)&(ys < height))
    if not valid_x.size or not valid_y.size:
        return
    # The accepted runs are contiguous because the stretch map is monotonic.
    # Snapshot rows once before writing overlapping pixels; take copies RGB
    # spans in C without the per-pixel broadcast indexing overhead.
    rows = source[ys[valid_y], :, :3]
    target = current[valid_y[0]:valid_y[-1]+1, valid_x[0]:valid_x[-1]+1, :3]
    np.take(rows, xs[valid_x], axis=1, out=target, mode="clip")


class PixelateTransition:
    def __init__(self, effect, size, checkpoint=None):
        validate_size(size)
        self.effect, self.size, self.checkpoint = effect, size, checkpoint
        self.percent = 0
        self.original = self.current = self.incoming = None

    def bind(self, before, after):
        import numpy as np
        if before.size != self.size or after.size != self.size:
            raise ValueError("像素化转场图片尺寸已改变，请重新准备转场。")
        if self.current is None:
            self.original = np.array(before, copy=True)
            self.current = self.original.copy()
            self.incoming = np.asarray(after)

    def update(self, progress):
        from .slideshow_rules import quantized_progress
        if self.current is None:
            raise ValueError("像素化转场尚未准备图片，请重新开始预览。")
        percent = quantized_progress(progress)
        if percent != self.percent:
            if self.checkpoint:
                self.checkpoint()
            draw(self.current, self.incoming, percent/100)
            self.percent = percent

    def update_duration(self, progress):
        from .slideshow_rules import quantized_progress
        percent = quantized_progress(progress)
        if percent < self.percent:
            self.current[:] = self.original
            self.percent = 0
        for callback in range(self.percent+1, percent+1):
            self.update(callback/100)

    def frame(self, before, after, progress):
        from PIL import Image
        self.bind(before, after)
        self.update(progress)
        return Image.fromarray(self.current)

    def close(self):
        self.original = self.current = self.incoming = None


def player(language):
    """Emit geometry and state advancement from the same integer expressions."""
    from .slideshow_rules import QUANTIZATION, expression
    cpp = language == "cpp"
    output = [
        "struct TransitionPixelateArea {int percent,sx,sy,sw,sh,dx,dy,dw,dh,weight;};"
        "inline TransitionPixelateArea transitionPixelateArea(int w,int h,double p){"
        if cpp else "function transitionPixelateArea(w,h,p){",
    ]
    for key, source in QUANTIZATION + GEOMETRY:
        output.append(("[[maybe_unused]] const double " if cpp else "const ") +
                      key + "=" + expression(source, language) + ";")
    fields = ("percent", "sx", "sy", "sw", "sh", "dx", "dy", "dw", "dh", "weight")
    output.append("return {" + ",".join(f"int({key})" if cpp else key for key in fields) + "};}")
    if cpp:
        output.append(r"""
struct TransitionPixelatePlan {
int w=0,h=0,percent=0,pixelStep=4,channels=3;
std::vector<unsigned char> original,current;
};
inline bool transitionPreparePixelate(TransitionPixelatePlan& plan,int w,int h,
const unsigned char* before,std::ptrdiff_t stride,int pixelStep=4,int channels=3){
if(w<4||h<4||channels<3||pixelStep<channels)return false;
plan={};plan.w=w;plan.h=h;plan.pixelStep=pixelStep;plan.channels=channels;
plan.original.resize(size_t(w)*h*pixelStep);
for(int y=0;y<h;++y)std::copy_n(before+std::ptrdiff_t(y)*stride,w*pixelStep,
plan.original.data()+size_t(y)*w*pixelStep);
plan.current=plan.original;return true;}
inline bool transitionPixelateDraw(TransitionPixelatePlan& plan,const unsigned char* incoming,
std::ptrdiff_t incomingStride,double p){
const auto a=transitionPixelateArea(plan.w,plan.h,p);
const int w=plan.w,h=plan.h,step=plan.pixelStep,stride=w*step;
if(!a.percent)return true;
if(a.percent==100){
for(int y=0;y<h;++y){std::copy_n(incoming+std::ptrdiff_t(y)*incomingStride,stride,
plan.current.data()+size_t(y)*stride);}
return true;}
if(a.percent>=41&&a.percent<=59){
if(a.sx<0||a.sy<0||a.sx+a.sw>w||a.sy+a.sh>h)return false;
for(int y=a.sy;y<a.sy+a.sh;++y)for(int x=a.sx;x<a.sx+a.sw;++x)
for(int c=0;c<3;++c){
auto& value=plan.current[size_t(y)*stride+x*step+c];
value=transitionFadeChannel(value,incoming[std::ptrdiff_t(y)*incomingStride+x*step+c],a.weight);}}
const bool old=a.percent<=59;
// Snapshot only the source rectangle; subsequent writes may overlap it.
std::vector<unsigned char> snapshot;
if(old){
snapshot.resize(size_t(a.sw)*a.sh*step);
const int left=std::max(0,a.sx),right=std::min(w,a.sx+a.sw);
if(left<right)for(int y=0;y<a.sh;++y)
if(a.sy+y>=0&&a.sy+y<h)
std::copy_n(plan.current.data()+size_t(a.sy+y)*stride+left*step,(right-left)*step,
snapshot.data()+(size_t(y)*a.sw+left-a.sx)*step);}
std::vector<int> xs(w);
for(int x=0;x<w;++x)xs[x]=transitionStretchSample(a.sw,a.dw,x-a.dx,true);
for(int y=0;y<h;++y){
const int sy=transitionStretchSample(a.sh,a.dh,y-a.dy,false);
if(a.sy+sy<0||a.sy+sy>=h)continue;
for(int x=0;x<w;++x){
const int sx=xs[x];if(a.sx+sx<0||a.sx+sx>=w)continue;
const auto* source=old?snapshot.data()+(size_t(sy)*a.sw+sx)*step:
incoming+std::ptrdiff_t(a.sy+sy)*incomingStride+(a.sx+sx)*step;
std::copy_n(source,3,plan.current.data()+size_t(y)*stride+x*step);}}
return true;}
inline bool transitionUpdatePixelate(TransitionPixelatePlan& plan,const unsigned char* incoming,
std::ptrdiff_t incomingStride,double p,bool duration=false){
if(plan.w<4||plan.h<4||plan.current.empty())return false;
const int percent=transitionQuantizedProgress(p);
if(duration&&percent<plan.percent){plan.current=plan.original;plan.percent=0;}
if(duration){
while(plan.percent<percent){
const int next=plan.percent+1;
if(!transitionPixelateDraw(plan,incoming,incomingStride,next/100.0))return false;
plan.percent=next;}}
else if(percent!=plan.percent){
if(!transitionPixelateDraw(plan,incoming,incomingStride,percent/100.0))return false;
plan.percent=percent;}
return true;}
""")
    else:
        output.append(r"""
function transitionPreparePixelate(w,h,before,pixelStep=4){
if(w<4||h<4)throw new Error('__ERROR__');
return {w,h,percent:0,pixelStep,original:before.slice(),current:before.slice()};}
function transitionPixelateDraw(plan,incoming,p){
const a=transitionPixelateArea(plan.w,plan.h,p),{w,h,pixelStep:step,current}=plan;
if(!a.percent)return;
if(a.percent===100){current.set(incoming);return;}
if(a.percent>=41&&a.percent<=59){
if(a.sx<0||a.sy<0||a.sx+a.sw>w||a.sy+a.sh>h)throw new Error('__ERROR__');
for(let y=a.sy;y<a.sy+a.sh;++y)for(let x=a.sx;x<a.sx+a.sw;++x)
for(let c=0;c<3;++c){
const offset=(y*w+x)*step+c;
current[offset]=transitionFadeChannel(current[offset],incoming[offset],a.weight);}}
const old=a.percent<=59;
let snapshot=null;
if(old){
snapshot=new Uint8Array(a.sw*a.sh*step);
const left=Math.max(0,a.sx),right=Math.min(w,a.sx+a.sw);
if(left<right)for(let y=0;y<a.sh;++y)if(a.sy+y>=0&&a.sy+y<h){
const offset=((a.sy+y)*w+left)*step;
snapshot.set(current.subarray(offset,offset+(right-left)*step),(y*a.sw+left-a.sx)*step);}}
const xs=new Int32Array(w);
for(let x=0;x<w;++x)xs[x]=transitionStretchSample(a.sw,a.dw,x-a.dx,true);
for(let y=0;y<h;++y){
const sy=transitionStretchSample(a.sh,a.dh,y-a.dy,false);
if(a.sy+sy<0||a.sy+sy>=h)continue;
for(let x=0;x<w;++x){
const sx=xs[x];if(a.sx+sx<0||a.sx+sx>=w)continue;
const source=old?snapshot:incoming;
const offset=old?(sy*a.sw+sx)*step:((a.sy+sy)*w+a.sx+sx)*step;
for(let c=0;c<3;++c)current[(y*w+x)*step+c]=source[offset+c];}}}
function transitionUpdatePixelate(plan,incoming,p,duration=false){
const percent=transitionQuantizedProgress(p);
if(duration&&percent<plan.percent){plan.current.set(plan.original);plan.percent=0;}
if(duration){while(plan.percent<percent){
const next=plan.percent+1;transitionPixelateDraw(plan,incoming,next/100);plan.percent=next;}}
else if(percent!==plan.percent){transitionPixelateDraw(plan,incoming,percent/100);plan.percent=percent;}}
""".replace("__ERROR__", ERROR))
    return "\n".join(output)
