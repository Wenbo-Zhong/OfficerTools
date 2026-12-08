"""Compile pinned Wine rounded-region bodies as an independent pixel oracle."""
import argparse
import ctypes
import hashlib
import json
import random
import subprocess
from pathlib import Path

from tools.verify_polygon_sampling import body, REGION_HASH, WINE_REVISION


def build(folder):
    folder = Path(folder).resolve()
    source = folder / "wine-region.c"
    if hashlib.sha256(source.read_bytes()).hexdigest() != REGION_HASH:
        raise ValueError("Unexpected rounded-region reference source")
    text = source.read_text()
    code = r"""
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
typedef int INT;typedef int BOOL;typedef int64_t INT64;
typedef struct {int left,top,right,bottom;} RECT;
typedef struct {int obj;RECT* rects;int numRects,size;RECT extents;} WINEREGION;
typedef WINEREGION* HRGN;
#define WINAPI
#define TRUE 1
#define FALSE 0
#define RGN_DEFAULT_RECTS 4
#define NTGDI_OBJ_REGION 0
#define TRACE(...) ((void)0)
#define min(a,b) ((a)<(b)?(a):(b))
#define max(a,b) ((a)>(b)?(a):(b))
static int region_funcs;
static WINEREGION* alloc_region(int n){WINEREGION* p=calloc(1,sizeof(*p));p->size=n+2;
p->rects=calloc(p->size,sizeof(RECT));return p;}
static void free_region(WINEREGION* p){free(p->rects);free(p);}
static HRGN alloc_gdi_handle(void* p,int type,void* funcs){(void)type;(void)funcs;return p;}
static WINEREGION* GDI_GetObjPtr(HRGN p,int type){(void)type;return p;}
static void GDI_ReleaseObj(HRGN p){(void)p;}
BOOL NtGdiSetRectRgn(HRGN,int,int,int,int);
"""
    code += body(text, "static inline void empty_region") + "\n"
    for name in ("HRGN WINAPI NtGdiCreateRectRgn", "BOOL WINAPI NtGdiSetRectRgn",
                 "HRGN WINAPI NtGdiCreateRoundRectRgn", "HRGN WINAPI NtGdiCreateEllipticRgn"):
        code += body(text, name) + "\n"
    code += r"""
int rounded_mask(int l,int t,int r,int b,int ew,int eh,int w,int h,unsigned char* out){
WINEREGION* obj=NtGdiCreateRoundRectRgn(l,t,r,b,ew,eh);memset(out,0,(size_t)w*h);
if(!obj)return -1;
for(int i=0;i<obj->numRects;++i){RECT a=obj->rects[i];
for(int y=max(0,a.top);y<min(h,a.bottom);++y){int left=max(0,a.left),right=min(w,a.right);
if(left<right)memset(out+(size_t)y*w+left,1,right-left);}}
int count=obj->numRects;free_region(obj);return count;
}
"""
    output, library = folder / "wine-rounded-oracle.c", folder / "wine-rounded-oracle.dylib"
    output.write_text(code)
    process = subprocess.run(["cc", "-O2", "-shared", "-fPIC", str(output), "-o", str(library)],
                             capture_output=True, text=True)
    (folder / "wine-rounded-compile.log").write_text(process.stdout + process.stderr)
    if process.returncode:
        raise RuntimeError(process.stdout + process.stderr)
    return library


class Rounded:
    def __init__(self, library):
        self.library = ctypes.CDLL(str(Path(library).resolve()))
        self.library.rounded_mask.argtypes = [ctypes.c_int]*8 + [ctypes.POINTER(ctypes.c_ubyte)]
        self.library.rounded_mask.restype = ctypes.c_int

    def mask(self, arguments, width, height):
        output = (ctypes.c_ubyte*(width*height))()
        if self.library.rounded_mask(*arguments, width, height, output) < 0:
            raise RuntimeError("Rounded-region reference allocation failed")
        return bytes(output)


def proposed(arguments, width, height):
    from officertools.engine.slideshow_rounded import rectangles
    output = bytearray(width*height)
    for l, t, r, b in rectangles(arguments):
        for y in range(max(0, t), min(height, b)):
            left, right = max(0, l), min(width, r)
            if left < right:
                output[y*width+left:y*width+right] = b"\1"*(right-left)
    return bytes(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sources", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    options = parser.parse_args()
    oracle = Rounded(build(options.sources))
    cases = []
    for width in range(41):
        for height in range(41):
            for ew, eh in ((width, height), (1, 1), (2, 2), (3, 7), (height, width), (-width, -height)):
                cases.append([2, 3, 2+width, 3+height, ew, eh])
    randomizer = random.Random(0x524f554e)
    cases.extend([[randomizer.randrange(-50, 80) for _ in range(6)] for _ in range(1000)])
    failures, records = [], []
    for arguments in cases:
        expected = oracle.mask(arguments, 43, 41)
        if expected != proposed(arguments, 43, 41):
            failures.append(dict(arguments=arguments))
        if len(records) < 216 or arguments in cases[-30:]:
            records.append(dict(arguments=arguments, size=[43, 41],
                                sha256=hashlib.sha256(expected).hexdigest()))
    report = dict(boundary="Actual Wine rounded/elliptic/rectangle bodies; handle/allocation shell "
                           "substituted; not Windows GDI",
                  wine_revision=WINE_REVISION, region_sha256=REGION_HASH,
                  comparisons=len(cases), failures=len(failures), examples=failures[:5], records=records)
    options.output.write_text(json.dumps(report, separators=(",", ":")))
    print(json.dumps({k: v for k, v in report.items() if k != "records"}, indent=2))
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
