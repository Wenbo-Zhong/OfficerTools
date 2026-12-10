"""Original random thresholds and channel order, with a portable bitmap seed.

TPicShow seeds from a Windows bitmap Handle and restores Delphi's global
RandSeed after drawing. We use CRC32 of top-to-bottom RGB instead: identical
rendered pixels reproduce the same plan, without shared mutable RNG state.
Only a compact threshold image is retained for the current transition.
"""
import zlib

from .slideshow_rules import RULES, EFFECTS, QUANTIZATION, calculate, expression

MULTIPLIER = 134775813
MODULUS = 1 << 32
WORD = 1 << 16
CRC_POLYNOMIAL = 0xedb88320
PLAN = (
    ("block", "2*(floor(min(w,h)/50)+1) if mode==1 else 1"),
    ("cols", "1 if mode==3 else ceil(w/block)"),
    ("rows", "1 if mode==4 else ceil(h/block)"),
)
INDEX = ("floor(x/block)*rows+floor(y/block) if mode==1 else "
         "h-1-y if mode==3 else x if mode==4 else (h-1-y)*w+x")
CHANNEL_WEIGHT = "min(256,max(0,floor((256*(percent-33*rank)+16.5)/33)))"


def mode(effect):
    return RULES[EFFECTS.index(effect)][3].get("random", 0)


def next_random(seed, limit):
    seed = (seed*MULTIPLIER+1) % MODULUS
    return seed*limit//MODULUS, seed


def advance_random(seed, count):
    """Skip LCG calls in logarithmic time, including original Random(0) calls."""
    multiplier, increment = MULTIPLIER, 1
    while count:
        if count & 1:
            seed = (seed*multiplier+increment) % MODULUS
        increment = (increment*(multiplier+1)) % MODULUS
        multiplier = multiplier*multiplier % MODULUS
        count //= 2
    return seed


def bitmap_seed(image):
    with image.convert("RGB") as rgb:
        return zlib.crc32(rgb.tobytes())


class RandomTransition:
    def __init__(self, effect, size, seed, checkpoint=None):
        from PIL import Image
        self.effect, self.size, self.seed = effect, size, seed
        self.mode = mode(effect)
        if not self.mode:
            raise ValueError("请选择随机转场效果。")
        self.thresholds = None
        if self.mode == 5:
            first, seed = next_random(seed, 3)
            second, seed = next_random(seed, 3)
            while second == first:
                second, seed = next_random(seed, 3)
            self.channels = (2-first, 2-second, 2-(~(first | second) & 3))
            return
        values = dict(w=size[0], h=size[1], mode=self.mode)
        for key, source in PLAN:
            values[key] = int(calculate(source, values))
        self.block = values["block"]
        cols, rows = values["cols"], values["rows"]
        data = bytearray(cols*rows)
        for index in range(len(data)):
            if checkpoint is not None and index % 65536 == 0:
                checkpoint()
            data[index], seed = next_random(seed, 100)
        if self.mode == 1:
            data = bytes(data[x*rows+y] for y in range(rows) for x in range(cols))
        elif self.mode in (2, 3):
            data = bytes(data[(rows-1-y)*cols+x] for y in range(rows) for x in range(cols))
        self.thresholds = Image.frombytes("L", (cols, rows), bytes(data))

    def frame(self, before, after, progress):
        from PIL import Image
        if before.size != self.size or after.size != self.size:
            raise ValueError("随机转场图片尺寸已改变，请重新准备转场。")
        percent = calculate(QUANTIZATION[0][1], {"p": progress})
        if self.mode == 5:
            old, new = before.split(), after.split()
            output = [None]*3
            try:
                for rank, channel in enumerate(self.channels):
                    weight = calculate(CHANNEL_WEIGHT, dict(percent=percent, rank=rank))
                    output[channel] = Image.blend(old[channel], new[channel], weight/256)
                return Image.merge("RGB", output)
            finally:
                for band in old + new + tuple(output):
                    if band is not None:
                        band.close()
        mask = self.thresholds.point([255 if value < percent else 0 for value in range(256)])
        try:
            if self.mode == 1:
                cols, rows = mask.size
                expanded = mask.resize((cols*self.block, rows*self.block), Image.Resampling.NEAREST)
                mask.close()
                mask = expanded.crop((0, 0, *self.size))
                expanded.close()
            elif mask.size != self.size:
                expanded = mask.resize(self.size, Image.Resampling.NEAREST)
                mask.close()
                mask = expanded
            return Image.composite(after, before, mask)
        finally:
            mask.close()

    def close(self):
        if self.thresholds is not None:
            self.thresholds.close()
            self.thresholds = None


def prepare(effect, after, checkpoint=None, before=None):
    params = RULES[EFFECTS.index(effect)][3]
    if effect == "pixelate":
        from .slideshow_pixelate import PixelateTransition
        state = PixelateTransition(effect, after.size, checkpoint)
        if before is not None:
            state.bind(before, after)
        return state
    if params.get("uneven"):
        from .slideshow_uneven import UnevenTransition
        return UnevenTransition(effect, after.size, bitmap_seed(after), checkpoint)
    return RandomTransition(effect, after.size, bitmap_seed(after), checkpoint) if mode(effect) else None


def player_random(language):
    """Emit the same RNG, indexing and channel arithmetic for both players."""
    cpp = language == "cpp"
    output = []
    if cpp:
        output.append("#include <array>\n#include <cstdint>\n#include <cstddef>")
    output.append("inline int transitionRandomMode(int id){switch(id){"
                  if cpp else "function transitionRandomMode(id){switch(id){")
    for index, (_, _, _, params) in enumerate(RULES):
        if "random" in params:
            output.append(f"case {index}: return {params['random']};")
    output.append("default:return 0;}}")
    output.append(
        f"inline unsigned transitionRandomNext(uint32_t& seed,unsigned range){{"
        f"seed=seed*{MULTIPLIER}u+1u;return unsigned(uint64_t(seed)*range/{MODULUS}ull);}}"
        if cpp else
        f"function transitionRandomNext(state,range){{state.seed=(Math.imul(state.seed,{MULTIPLIER})+1)>>>0;"
        f"if(range<={1 << 21})return Math.floor(state.seed*range/{MODULUS});"
        f"return Math.floor((Math.floor(state.seed/{WORD})*range"
        f"+Math.floor((state.seed&{WORD-1})*range/{WORD}))/{WORD});}}")
    output.append(
        f"inline uint32_t transitionRandomAdvance(uint32_t seed,uint64_t count){{"
        f"uint32_t multiplier={MULTIPLIER}u,increment=1u;"
        "while(count){if(count&1)seed=seed*multiplier+increment;"
        "increment*=multiplier+1u;multiplier*=multiplier;count>>=1;}return seed;}"
        if cpp else
        f"function transitionRandomAdvance(seed,count){{let multiplier={MULTIPLIER},increment=1;"
        "while(count){if(count%2)seed=(Math.imul(seed,multiplier)+increment)>>>0;"
        "increment=Math.imul(increment,(multiplier+1)>>>0)>>>0;"
        "multiplier=Math.imul(multiplier,multiplier)>>>0;count=Math.floor(count/2);}return seed;}")
    output.append(
        "inline uint32_t transitionRandomSeed(const unsigned char* bytes,int w,int h,"
        "std::ptrdiff_t stride,int red=0,int pixelStep=4){"
        "static const auto table=[](){std::array<uint32_t,256> t{};"
        if cpp else
        "const transitionCRCTable=(()=>{const t=new Uint32Array(256);")
    output.append(
        f"for({'unsigned' if cpp else 'let'} i=0;i<256;++i){{"
        f"{'uint32_t' if cpp else 'let'} value=i;"
        f"for({'int' if cpp else 'let'} bit=0;bit<8;++bit)"
        f"value=(value{'>>' if cpp else '>>>'}1)^((value&1)?{CRC_POLYNOMIAL}{'u' if cpp else ''}:0);"
        "t[i]=value;}return t;}" + ("();" if cpp else ")();"))
    if not cpp:
        output.append("function transitionRandomSeed(bytes,w,h,stride=w*4,red=0,pixelStep=4){"
                      "const table=transitionCRCTable;")
    output.append(("uint32_t " if cpp else "let ") + "crc=0xffffffff;")
    output.append(
        f"for({'int' if cpp else 'let'} y=0;y<h;++y){{for({'int' if cpp else 'let'} x=0;x<w;++x){{"
        f"for({'int' if cpp else 'let'} c=0;c<3;++c){{"
        + ("std::ptrdiff_t" if cpp else "const")
        + " offset=y*stride+x*pixelStep+(red==2?2-c:c);"
        f"crc=(crc{'>>' if cpp else '>>>'}8)^table[(crc^bytes[offset])&255];}}}}}}\n"
        + ("return crc^0xffffffffu;}" if cpp else "return (crc^0xffffffff)>>>0;}"))
    if cpp:
        output.append("struct TransitionRandomPlan { int mode=0,w=0,h=0,block=1,cols=0,rows=0;"
                      "uint32_t seed=0;std::vector<unsigned char> data;std::array<int,3> channels{}; };")
    output.append("inline TransitionRandomPlan transitionPrepareRandom(int mode,int w,int h,uint32_t seed){"
                  "TransitionRandomPlan plan;plan.mode=mode;plan.w=w;plan.h=h;plan.seed=seed;"
                  if cpp else
                  "function transitionPrepareRandom(mode,w,h,seed){const plan={mode,w,h,seed};"
                  "const state={seed};")
    random = "transitionRandomNext(seed," if cpp else "transitionRandomNext(state,"
    output.append("if(mode==5){"
                  + ("int" if cpp else "const") + " first=" + random + "3);"
                  + ("int" if cpp else "let") + " second=" + random + "3);"
                  "while(second==first)second=" + random + "3);"
                  "plan.channels=" + ("{" if cpp else "[")
                  + "2-first,2-second,2-(~(first|second)&3)" + ("};" if cpp else "];")
                  + "return plan;}")
    for key, source in PLAN:
        output.append(("const double " if cpp else "const ") + key + "=" +
                      expression(source, language) + ";plan." + key + "=" + key + ";")
    output.append("plan.data.resize(cols*rows);" if cpp else "plan.data=new Uint8Array(cols*rows);")
    output.append(f"for({'size_t' if cpp else 'let'} i=0;i<plan.data.{'size()' if cpp else 'length'};++i){{"
                  "plan.data[i]=" + random + "100);}\nreturn plan;}")
    output.append("inline std::array<int,3> transitionRandomWeights(const TransitionRandomPlan& plan,double p){"
                  "std::array<int,3> weights{};"
                  if cpp else "function transitionRandomWeights(plan,p){const weights=[0,0,0];")
    output.append(("const double " if cpp else "const ") + "percent=" +
                  expression(QUANTIZATION[0][1], language) + ";")
    output.append(f"for({'int' if cpp else 'let'} rank=0;rank<3;++rank){{"
                  "weights[plan.channels[rank]]=" + expression(CHANNEL_WEIGHT, language) + ";}\nreturn weights;}")
    output.append("inline int transitionRandomIndex(const TransitionRandomPlan& plan,int x,int y){"
                  if cpp else "function transitionRandomIndex(plan,x,y){")
    for key in ("w", "h", "mode", "block", "rows"):
        output.append(("const int " if cpp else "const ") + key + "=plan." + key + ";")
    output.append("return " + expression(INDEX, language) + ";}")
    output.append(
        "inline void transitionRandomPaint(const TransitionRandomPlan& plan,const unsigned char* before,"
        "std::ptrdiff_t beforeStride,const unsigned char* after,std::ptrdiff_t afterStride,"
        "unsigned char* output,std::ptrdiff_t outputStride,double p,int red=0,int pixelStep=4){"
        if cpp else
        "function transitionRandomPaint(plan,before,beforeStride,after,afterStride,output,outputStride,"
        "p,red=0,pixelStep=4){")
    output.append(("const double " if cpp else "const ") + "percent=" +
                  expression(QUANTIZATION[0][1], language) + ";")
    output.append(("const auto " if cpp else "const ") + "weights=plan.mode==5?"
                  "transitionRandomWeights(plan,p):" + ("std::array<int,3>{};" if cpp else "[0,0,0];"))
    output.append(f"for({'int' if cpp else 'let'} y=0;y<plan.h;++y)"
                  f"for({'int' if cpp else 'let'} x=0;x<plan.w;++x){{"
                  + ("const bool " if cpp else "const ")
                  + "copy=plan.mode!=5&&plan.data[transitionRandomIndex(plan,x,y)]<percent;"
                  f"for({'int' if cpp else 'let'} c=0;c<3;++c){{"
                  + ("const int " if cpp else "const ") + "channel=red==2?2-c:c;"
                  + ("const auto " if cpp else "const ") + "a=before[y*beforeStride+x*pixelStep+channel];"
                  + ("const auto " if cpp else "const ") + "b=after[y*afterStride+x*pixelStep+channel];"
                  "output[y*outputStride+x*pixelStep+channel]=plan.mode==5?"
                  "transitionFadeChannel(a,b,weights[c]):copy?b:a;}}}")
    return "\n".join(output)
