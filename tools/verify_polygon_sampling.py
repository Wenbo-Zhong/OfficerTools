"""Compile pinned Wine winding scan conversion as an independent pixel oracle.

Extracted LGPL source and its compiled library stay in the investigation
directory. This tool does not execute Windows GDI.
"""
import argparse
import ctypes
import hashlib
import json
import random
import subprocess
from pathlib import Path

WINE_REVISION = "9375e13e1e0d25bed4aa7b3eaf318def8bcc74bd"
REGION_HASH = "5dc525867d05674b20f78d9568ebd61c81b6ac2c7fb9920c603c759de95c9f3d"
LIST_HASH = "0a26ad30970b147c06f2068e6e419f88b638db03414aed653fc4df594ef73ae7"


def body(text, signature):
    start = text.index(signature)
    first = text.index("{", start)
    depth, end = 1, first + 1
    while depth:
        depth += (text[end] == "{") - (text[end] == "}")
        end += 1
    return text[start:end]


def build(folder):
    folder = Path(folder).resolve()
    region = folder / "wine-region.c"
    if hashlib.sha256(region.read_bytes()).hexdigest() != REGION_HASH:
        raise ValueError("Unexpected Wine polygon reference source")
    if hashlib.sha256((folder/"wine-list.h").read_bytes()).hexdigest() != LIST_HASH:
        raise ValueError("Unexpected Wine list reference source")
    text = region.read_text()
    code = r"""
#include <assert.h>
#include <limits.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include "wine-list.h"
typedef int INT;typedef int BOOL;
typedef struct {int x,y;} POINT;
typedef struct {int left,top,right,bottom;} RECT;
typedef struct {RECT* rects;int numRects,size;RECT extents;} WINEREGION;
#define TRUE 1
#define FALSE 0
#define WINDING 2
#define WARN(...) ((void)0)
#define min(a,b) ((a)<(b)?(a):(b))
#define max(a,b) ((a)>(b)?(a):(b))
#define LARGE_COORDINATE INT_MAX
#define SMALL_COORDINATE INT_MIN
// These two routines only compress storage, never change covered pixels.
static int REGION_Coalesce(WINEREGION* obj,int prev,int cur){(void)obj;(void)prev;return cur;}
static void REGION_compact(WINEREGION* obj){(void)obj;}
"""
    code += body(text, "struct bres_info") + ";\n"
    for signature in ("static inline void bres_init_polygon", "static inline void bres_incr_polygon"):
        code += body(text, signature) + "\n"
    start = text.index("typedef struct edge_table_entry")
    end = text.index("/* Note the parameter order", start)
    code += text[start:end]
    for signature in ("static void REGION_InsertEdgeInET", "static unsigned int REGION_CreateEdgeTable",
                      "static void REGION_loadAET", "static void REGION_computeWAET",
                      "static inline BOOL next_scanline", "static void REGION_FreeStorage",
                      "static void scan_convert"):
        code += body(text, signature) + "\n"
    code += r"""
int polygon_mask(const POINT* points,int count,int width,int height,unsigned char* out){
EdgeTable table;ScanLineListBlock block;RECT clip={0,0,width,height};
EdgeTableEntry* edges=calloc(count,sizeof(*edges));
unsigned total=REGION_CreateEdgeTable(&count,1,points,&table,edges,&block,&clip);
WINEREGION obj={0};obj.size=total+1;obj.rects=calloc(obj.size,sizeof(RECT));
if(total)scan_convert(&obj,&table,WINDING,&clip);
memset(out,0,(size_t)width*height);
for(int i=0;i<obj.numRects;++i){
RECT r=obj.rects[i];int l=max(0,r.left),t=max(0,r.top),b=min(height,r.bottom),rr=min(width,r.right);
for(int y=t;y<b;++y)if(l<rr)memset(out+(size_t)y*width+l,1,rr-l);}
REGION_FreeStorage(block.next);free(edges);free(obj.rects);return obj.numRects;
}
"""
    source = folder / "wine-winding-oracle.c"
    library = folder / "wine-winding-oracle.dylib"
    source.write_text(code)
    compilation = subprocess.run(["cc", "-shared", "-fPIC", "-O2", str(source), "-o", str(library)],
                                 capture_output=True, text=True)
    (folder / "wine-winding-compile.log").write_text(compilation.stdout + compilation.stderr)
    if compilation.returncode:
        raise RuntimeError(compilation.stdout + compilation.stderr)
    return library


class Winding:
    def __init__(self, library):
        self.library = ctypes.CDLL(str(Path(library).resolve()))
        self.library.polygon_mask.argtypes = [ctypes.POINTER(ctypes.c_int), ctypes.c_int,
                                             ctypes.c_int, ctypes.c_int,
                                             ctypes.POINTER(ctypes.c_ubyte)]
        self.library.polygon_mask.restype = ctypes.c_int

    def mask(self, points, width, height):
        data = (ctypes.c_int * (len(points)*2))(*(value for point in points for value in point))
        output = (ctypes.c_ubyte * (width*height))()
        self.library.polygon_mask(data, len(points), width, height, output)
        return bytes(output)


def proposed(points, width, height):
    """Independent closed-form edges with a nonzero winding accumulator."""
    output = bytearray(width*height)
    for y in range(height):
        edges = []
        for (x1, y1), (x2, y2) in zip(points, points[1:]+points[:1]):
            if y1 == y2:
                continue
            direction = 1 if y2 > y1 else -1
            if y2 < y1:
                x1, x2, y1, y2 = x2, x1, y2, y1
            if y1 <= y < y2:
                x = x1 - ((-(x2-x1)*(y-y1))//(y2-y1))
                edges.append((x, direction))
        edges.sort()
        winding = 0
        start = None
        for x, direction in edges:
            previous, winding = winding, winding + direction
            if previous == 0 and winding != 0:
                start = x
            elif previous != 0 and winding == 0:
                left, right = max(0, start), min(width, x)
                if left < right:
                    output[y*width+left:y*width+right] = b"\1"*(right-left)
    return bytes(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sources", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    options = parser.parse_args()
    oracle = Winding(build(options.sources))
    randomizer = random.Random(0x504f4c59)
    cases = [
        [[0, 0], [8, 0], [0, 8]], [[0, 8], [8, 0], [8, 8]],
        [[0, 0], [8, 8], [0, 8], [8, 0]], [[0, 0], [8, 0], [8, 8], [0, 8]],
        [[0, 0], [8, 0], [8, 8], [0, 8], [0, 0], [8, 0], [8, 8], [0, 8]],
    ]
    for count in (3, 4, 5, 8, 24):
        cases.extend([[randomizer.choices(range(-20, 45), k=2) for _ in range(count)]
                      for _ in range(300)])
    failures, records = [], []
    for points in cases:
        for width, height in ((9, 7), (31, 19), (19, 31)):
            actual = oracle.mask(points, width, height)
            expected = proposed(points, width, height)
            if actual != expected:
                failures.append(dict(points=points, size=[width, height]))
            if len(records) < 30:
                records.append(dict(points=points, size=[width, height], mask=list(actual)))
    report = dict(boundary="Actual Wine winding scan conversion; compression-only helpers replaced; "
                           "not Windows GDI",
                  wine_revision=WINE_REVISION, region_sha256=REGION_HASH,
                  list_sha256=hashlib.sha256((options.sources/"wine-list.h").read_bytes()).hexdigest(),
                  comparisons=len(cases)*3, failures=len(failures), examples=failures[:10],
                  records=records)
    options.output.write_text(json.dumps(report, indent=2))
    print(json.dumps({k: v for k, v in report.items() if k != "records"}, indent=2))
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
