"""Compile exact Wine clipping and row bodies as an independent sampling oracle.

The extracted LGPL code remains in the temporary investigation directory.
This does not execute Windows GDI or establish Windows pixel acceptance.
"""
import ctypes
import argparse
import hashlib
import json
import subprocess
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--sources", type=Path, required=True,
                    help="Directory containing the three pinned wine-*.c files; generated C/library stay here.")
parser.add_argument("--output", type=Path, required=True)
options = parser.parse_args()
WORK = options.sources.resolve()
SOURCE_HASHES = {
    "wine-bitblt.c": "f6e10d740700f1d5acb13731734e45f62b9944542ccfdcc6fa799e9af4769f45",
    "wine-objects.c": "0019d161d596b034bac6d4973f7aa890d24ce8c3f438928dfd6ddd2404b711a3",
    "wine-primitives.c": "34810fb1c6ab0ce58643732f4273ac77d2e75ea983c291c12ac1d4b0fd772acc",
}
for name, expected in SOURCE_HASHES.items():
    if hashlib.sha256((WORK/name).read_bytes()).hexdigest() != expected:
        raise ValueError("Unexpected Wine reference source: " + name)


def body(text, signature):
    start = text.index(signature)
    first = text.index("{", start)
    depth = 1
    end = first + 1
    while depth:
        depth += (text[end] == "{") - (text[end] == "}")
        end += 1
    return text[start:end]


objects = (WORK / "wine-objects.c").read_text()
bitblt = (WORK / "wine-bitblt.c").read_text()
primitives = (WORK / "wine-primitives.c").read_text()
code = r"""
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
typedef int BOOL;typedef int INT;typedef int LONG;
typedef int64_t INT64;typedef uint32_t DWORD;
#define TRUE 1
#define FALSE 0
#define ERROR_SUCCESS 0
#define ERROR_NO_DATA 1
#define STRETCH_DELETESCANS 3
#define STRETCH_ANDSCANS 1
typedef struct {int x,y;} POINT;
typedef struct {int left,top,right,bottom;} RECT;
typedef struct {unsigned int dx,dy;int bias;DWORD octant;} bres_params;
struct stretch_params {int err_start,err_add_1,err_add_2;unsigned int length;int dst_inc,src_inc;};
typedef struct {DWORD *bits;} dib_info;
struct rop_codes {int unused;};
static DWORD* get_pixel_ptr_32(const dib_info* dib,int x,int y){(void)y;return dib->bits+x;}
static void rop_codes_from_stretch_mode(int mode,struct rop_codes* codes){(void)mode;(void)codes;abort();}
static void do_rop_codes_32(DWORD* dst,DWORD src,const struct rop_codes* codes){
(void)dst;(void)src;(void)codes;abort();}
#define X_MAJOR_MASK 0x99
#define POS_SLOPE_MASK 0x33
#define OUT_LEFT 1
#define OUT_RIGHT 2
#define OUT_TOP 4
#define OUT_BOTTOM 8
"""
for name in ("static inline BOOL is_xmajor", "static inline BOOL is_pos_slope",
             "static inline DWORD calc_outcode", "int clip_line"):
    code += "\n" + body(objects, name)
code += "\n" + body(bitblt, "static DWORD calc_1d_stretch_params")
for name in ("static void stretch_row_32", "static void shrink_row_32"):
    code += "\n" + body(primitives, name)
code += r"""
int sample_axis(int src_len,int dst_len,int clip_first,int clip_last,int horizontal,int* out){
struct stretch_params p;BOOL stretch;LONG ds,ss,de,se;
for(int i=0;i<dst_len;++i)out[i]=-1;
if(calc_1d_stretch_params(0,dst_len,clip_first,clip_last,0,src_len,0,src_len,
&ds,&ss,&de,&se,&p,&stretch))return 0;
if(horizontal){
DWORD* src=calloc(src_len+8,sizeof(DWORD));DWORD* dst=calloc(dst_len+8,sizeof(DWORD));
for(int i=0;i<src_len;++i)src[i]=i+1;
dib_info a={dst},b={src};POINT d={ds,0},s={ss,0};
if(stretch)stretch_row_32(&a,&d,&b,&s,&p,STRETCH_DELETESCANS,FALSE);
else shrink_row_32(&a,&d,&b,&s,&p,STRETCH_DELETESCANS,FALSE);
for(int i=0;i<dst_len;++i)if(dst[i])out[i]=dst[i]-1;
free(src);free(dst);
}else{
int err=p.err_start;
// Exact vertical source selection from stretch_bitmapinfo COLORONCOLOR.
if(stretch){while(p.length--){out[ds]=ss;
if(err>0){ss+=p.src_inc;err+=p.err_add_1;}else err+=p.err_add_2;ds+=p.dst_inc;}}
else{int merged_rows=0;while(p.length--){
if(!merged_rows)out[ds]=ss;merged_rows++;
if(err>0){ds+=p.dst_inc;merged_rows=0;err+=p.err_add_1;}
else err+=p.err_add_2;ss+=p.src_inc;}}
}
return 1;
}
int sample_signed_axis(int src_start,int src_len,int dst_start,int dst_len,
int src_limit,int dst_limit,int horizontal,int* out){
struct stretch_params p;BOOL stretch;LONG ds,ss,de,se;
for(int i=0;i<dst_limit;++i)out[i]=-1;
if(!src_len||!dst_len)return 0;
if(calc_1d_stretch_params(dst_start,dst_len,0,dst_limit,src_start,src_len,0,src_limit,
&ds,&ss,&de,&se,&p,&stretch))return 0;
if(horizontal){
DWORD* src=calloc(src_limit+8,sizeof(DWORD));DWORD* dst=calloc(dst_limit+8,sizeof(DWORD));
for(int i=0;i<src_limit;++i)src[i]=i+1;
dib_info a={dst},b={src};POINT d={ds,0},s={ss,0};
if(stretch)stretch_row_32(&a,&d,&b,&s,&p,STRETCH_DELETESCANS,FALSE);
else shrink_row_32(&a,&d,&b,&s,&p,STRETCH_DELETESCANS,FALSE);
for(int i=0;i<dst_limit;++i)if(dst[i])out[i]=dst[i]-1;
free(src);free(dst);
}else{
int err=p.err_start;
if(stretch){while(p.length--){out[ds]=ss;
if(err>0){ss+=p.src_inc;err+=p.err_add_1;}else err+=p.err_add_2;ds+=p.dst_inc;}}
else{int merged_rows=0;while(p.length--){
if(!merged_rows)out[ds]=ss;merged_rows++;
if(err>0){ds+=p.dst_inc;merged_rows=0;err+=p.err_add_1;}
else err+=p.err_add_2;ss+=p.src_inc;}}
}
return 1;
}
"""
(WORK / "wine-sampling-oracle.c").write_text(code)
subprocess.run(["cc", "-shared", "-fPIC", "-O2", str(WORK / "wine-sampling-oracle.c"),
                "-o", str(WORK / "wine-sampling-oracle.dylib")], check=True)
library = ctypes.CDLL(str(WORK / "wine-sampling-oracle.dylib"))
library.sample_axis.argtypes = [ctypes.c_int]*5 + [ctypes.POINTER(ctypes.c_int)]
library.sample_axis.restype = ctypes.c_int
library.sample_signed_axis.argtypes = [ctypes.c_int]*7 + [ctypes.POINTER(ctypes.c_int)]
library.sample_signed_axis.restype = ctypes.c_int


def oracle(source, destination, first, last, horizontal):
    output = (ctypes.c_int * destination)()
    library.sample_axis(source, destination, first, last, horizontal, output)
    return list(output)


def proposed(source, destination, first, last, horizontal):
    output = [-1]*destination
    for n in range(first, last):
        if source > destination:
            value = (min(source-1, ((2*(n+1)*source+destination)//(2*destination))-1)
                     if horizontal else (2*n*source+destination)//(2*destination))
        else:
            value = ((2*n+1)*source-1)//(2*destination)
        output[n] = value
    return output


comparisons, failures, records = 0, [], []
for source in range(1, 101):
    for destination in range(1, 101):
        clips = sorted(set(((0, destination), (0, 1), (destination-1, destination),
                            (destination//3, max(destination//3+1, 2*destination//3)))))
        for first, last in clips:
            for horizontal in (0, 1):
                actual = oracle(source, destination, first, last, horizontal)
                expected = proposed(source, destination, first, last, horizontal)
                comparisons += 1
                if actual != expected:
                    failures.append(dict(source=source, destination=destination,
                                         clip=[first, last], horizontal=horizontal,
                                         oracle=actual, proposed=expected))
                if source <= 8 and destination <= 8:
                    records.append(dict(source=source, destination=destination,
                                        clip=[first, last], horizontal=horizontal, indices=actual))
signed_comparisons = 0
for extent in range(1, 101):
    for length in (1, max(1, extent//2), extent, extent+3):
        for source_sign in (-1, 1):
            for destination_sign in (-1, 1):
                for start in (-1, 0, extent//2, extent-1, extent):
                    for horizontal in (0, 1):
                        output = (ctypes.c_int * extent)()
                        library.sample_signed_axis(start, source_sign*length, start,
                                                   destination_sign*length, extent, extent,
                                                   horizontal, output)
                        expected = [-1]*extent
                        for index in range(length):
                            source = start+source_sign*index
                            destination = start+destination_sign*index
                            if 0 <= source < extent and 0 <= destination < extent:
                                expected[destination] = source
                        signed_comparisons += 1
                        if list(output) != expected:
                            failures.append(dict(extent=extent, length=length, start=start,
                                                 source_sign=source_sign, destination_sign=destination_sign,
                                                 horizontal=horizontal, oracle=list(output), proposed=expected))
report = dict(boundary="Extracted Wine clipping and COLORONCOLOR row loops, not Windows runtime",
              wine_revision="9375e13e1e0d25bed4aa7b3eaf318def8bcc74bd",
              source_sha256={name: hashlib.sha256((WORK/name).read_bytes()).hexdigest()
                             for name in ("wine-bitblt.c", "wine-objects.c", "wine-primitives.c")},
              comparisons=comparisons, signed_comparisons=signed_comparisons,
              failures=len(failures), examples=failures[:30], records=records)
options.output.write_text(json.dumps(report, indent=2))
print(json.dumps({k: v for k, v in report.items() if k != "records"}, indent=2))
if failures:
    raise SystemExit(1)
