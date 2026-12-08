"""Original vertices and independent winding pixels across the three players."""
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from functools import lru_cache
from pathlib import Path

import numpy as np

from officertools.engine.slideshow_effects import preview_frame
from officertools.engine.slideshow_rules import EFFECTS, RULES, player_geometry
from officertools.engine.slideshow_polygon import polygons, spans
from tests.test_slideshow_stretch import patterns

FIXTURES = Path(__file__).parent / "fixtures"


@lru_cache(None)
def polygon_records():
    return json.loads((FIXTURES / "slideshow_original_polygons.json").read_text())["records"]


class SlideshowPolygonTests(unittest.TestCase):
    def test_original_quantized_endpoints_use_full_images_before_geometry(self):
        failures = []
        effects = [name for name, _, _, params in RULES
                   if "original" in params and not params.get("random") and not params.get("uneven")]
        for size in ((1, 1), (9, 7), (65, 49)):
            before, after = patterns(*size)
            try:
                for effect in effects:
                    for progress in (.004999, .995001):
                        with preview_frame(before, after, effect, progress) as actual:
                            expected = before if progress < .5 else after
                            if actual.tobytes() != expected.tobytes():
                                failures.append((effect, size, progress))
            finally:
                before.close()
                after.close()
        self.assertEqual(failures, [], f"{len(failures)} quantized endpoint images differ")

    def test_vertices_and_combination_modes_match_three_shipped_originals(self):
        fixture = json.loads((FIXTURES / "slideshow_original_polygons.json").read_text())
        self.assertEqual(len(fixture["sources"]), 3)
        self.assertEqual({source["records"] for source in fixture["sources"]}, {3105})
        self.assertEqual(len({source["canvas_draw"] for source in fixture["sources"]}), 3)
        for row in polygon_records():
            if not 0 < row["progress"] < 100:
                continue
            shapes, full, xor = polygons(row["effect"], *row["size"], row["progress"]/100)
            with self.subTest(effect=row["effect"], size=row["size"], progress=row["progress"]):
                self.assertEqual(([list(map(list, shape)) for shape in shapes], full, xor),
                                 (row["polygons"], row["full"], row["xor"]))
                self.assertEqual(row["draw_api"],
                                 ["TCanvas.Draw" if row["original_style"] == 113 else "BitBlt"])

    def test_all_python_rgb_pixels_match_independent_winding_oracle(self):
        images = {}
        try:
            for row in polygon_records():
                size = tuple(row["size"])
                if size not in images:
                    images[size] = patterns(*size)
                with preview_frame(*images[size], row["effect"], row["progress"]/100) as actual:
                    self.assertEqual(hashlib.sha256(actual.tobytes()).hexdigest(), row["sha256"],
                                     (row["effect"], size, row["progress"]))
        finally:
            for pair in images.values():
                for image in pair:
                    image.close()

    def test_winding_handles_self_intersections_and_repeated_loops(self):
        fixture = json.loads((FIXTURES / "slideshow_winding_sampling.json").read_text())
        self.assertEqual((fixture["comparisons"], fixture["failures"]), (4515, 0))
        for row in fixture["records"]:
            width, height = row["size"]
            output = np.zeros((height, width), dtype=np.uint8)
            points = tuple(tuple(point) for point in row["points"])
            for y, left, right in spans(points, width, height):
                output[y, left:right] = 1
            self.assertEqual(output.ravel().tolist(), row["mask"])

    @unittest.skipUnless(shutil.which("node") and shutil.which("c++"), "Node/C++ unavailable")
    def test_generated_js_cpp_vertices_and_rgb_match_independent_reference(self):
        rows = [row for row in polygon_records() if row["size"] in ([9, 7], [31, 19], [19, 31])
                and 0 < row["progress"] < 100]
        queries = [[EFFECTS.index(row["effect"]), *row["size"], row["progress"]/100] for row in rows]
        javascript = player_geometry("js") + "\nconst queries=" + json.dumps(queries) + r"""
const crypto=require('crypto'),result=[];
for(const [id,w,h,p] of queries){
const output=new Uint8Array(w*h*3),after=new Uint8Array(w*h*3);
for(let y=0;y<h;++y)for(let x=0;x<w;++x){let a=(y*w+x)*3;
output.set([(x*17+y*11)%256,(x*3+y*19)%256,(x*13+y*7)%256],a);
after.set([(x*7+y*23+41)%256,(x*29+y*5+89)%256,(x*11+y*31+173)%256],a);}
transitionRegionPaint(id,w,h,p,output,after,3,3);
result.push({polygons:transitionPolygons(id,w,h,p),
hash:crypto.createHash('sha256').update(output).digest('hex')});}
console.log(JSON.stringify(result));
"""
        cpp = r"""
#include "slideshow_rules.h"
#include <iostream>
int main(){int id,w,h;double p;while(std::cin>>id>>w>>h>>p){
std::vector<unsigned char> out(w*h*3),after(w*h*3);
for(int y=0;y<h;++y)for(int x=0;x<w;++x){int a=(y*w+x)*3;
out[a]=(x*17+y*11)%256;out[a+1]=(x*3+y*19)%256;out[a+2]=(x*13+y*7)%256;
after[a]=(x*7+y*23+41)%256;after[a+1]=(x*29+y*5+89)%256;after[a+2]=(x*11+y*31+173)%256;}
transitionRegionPaint(id,w,h,p,out.data(),w*3,after.data(),w*3,3,3);
std::cout.write(reinterpret_cast<const char*>(out.data()),out.size());}}
"""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "polygon.js").write_text(javascript)
            results = json.loads(subprocess.check_output(["node", str(root / "polygon.js")], text=True))
            self.assertEqual(len(results), len(rows))
            for row, result in zip(rows, results):
                self.assertEqual(result["polygons"], row["polygons"], row)
                self.assertEqual(result["hash"], row["sha256"], row)
            (root / "slideshow_rules.h").write_text(player_geometry("cpp"))
            (root / "polygon.cpp").write_text(cpp)
            compilation = subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                                          str(root / "polygon.cpp"), "-o", str(root / "polygon")],
                                         capture_output=True, text=True)
            self.assertEqual(compilation.returncode, 0, compilation.stdout+compilation.stderr)
            output = subprocess.check_output([str(root / "polygon")],
                                             input="\n".join(" ".join(map(str, query))
                                                             for query in queries).encode())
            offset = 0
            for row in rows:
                size = row["size"][0]*row["size"][1]*3
                self.assertEqual(hashlib.sha256(output[offset:offset+size]).hexdigest(), row["sha256"], row)
                offset += size
            self.assertEqual(offset, len(output))

    @unittest.skipUnless(shutil.which("c++"), "C++ unavailable")
    def test_actual_native_helper_preserves_padding_negative_stride_and_releases_locks(self):
        self.check_native_helper(polygon_records())

    def check_native_helper(self, records):
        project = Path(sys._MEIPASS) if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]
        source = (project / "packaging/windows/slideshow_player.cpp").read_text()
        helper = source[source.index("static bool regionFrame("):source.index("static bool updateUnevenFrame(")]
        cpp = r"""
#include "slideshow_rules.h"
#include <iostream>
using BYTE=unsigned char;
enum Status{Ok,Error};constexpr int ImageLockModeRead=1,ImageLockModeWrite=2,PixelFormat32bppRGB=3;
struct Rect{Rect(int,int,int,int){};};struct BitmapData{void* Scan0=nullptr;int Stride=0;};
struct Bitmap{std::vector<BYTE> pixels;int w,h,stride,unlocks=0;bool fail=false;
Bitmap(int width,int height,bool negative,bool after):w(width),h(height),stride(negative?-(width*4+7):width*4+7){
pixels.assign(size_t(std::abs(stride))*h,0x7d);
for(int y=0;y<h;++y)for(int x=0;x<w;++x){size_t a=size_t(stride<0?h-y-1:y)*std::abs(stride)+x*4;
pixels[a+2]=after?(x*7+y*23+41)%256:(x*17+y*11)%256;
pixels[a+1]=after?(x*29+y*5+89)%256:(x*3+y*19)%256;
pixels[a]=after?(x*11+y*31+173)%256:(x*13+y*7)%256;}}
Status LockBits(Rect*,int,int,BitmapData* data){if(fail)return Error;
data->Scan0=pixels.data()+(stride<0?size_t(h-1)*(-stride):0);data->Stride=stride;return Ok;}
Status UnlockBits(BitmapData*){++unlocks;return Ok;}};
__HELPER__
int main(){int id,w,h,negative;double p;while(std::cin>>id>>w>>h>>p>>negative){
Bitmap before(w,h,negative,false),after(w,h,!negative,true);
if(!regionFrame(before,after,w,h,id,p)||before.unlocks!=1||after.unlocks!=1)return 2;
for(int y=0;y<h;++y){auto* row=before.pixels.data()+size_t(before.stride<0?h-y-1:y)*std::abs(before.stride);
for(int x=0;x<w;++x){char rgb[]={char(row[x*4+2]),char(row[x*4+1]),char(row[x*4])};
std::cout.write(rgb,3);if(row[x*4+3]!=0x7d)return 3;}
for(int x=w*4;x<std::abs(before.stride);++x)if(row[x]!=0x7d)return 4;}
Bitmap failed(w,h,false,false),incoming(w,h,false,true);incoming.fail=true;
if(regionFrame(failed,incoming,w,h,id,p)||failed.unlocks!=1||incoming.unlocks!=0)return 5;
failed.fail=true;failed.unlocks=0;if(regionFrame(failed,incoming,w,h,id,p)||failed.unlocks)return 6;}}
""".replace("__HELPER__", helper)
        rows = [row for row in records if row["size"] in ([9, 7], [31, 19])
                and row["progress"] in (1, 25, 50, 75, 99)]
        queries = [[EFFECTS.index(row["effect"]), *row["size"], row["progress"]/100, negative]
                   for row in rows for negative in (0, 1)]
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "slideshow_rules.h").write_text(player_geometry("cpp"))
            (root / "native.cpp").write_text(cpp)
            compilation = subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                                          str(root / "native.cpp"), "-o", str(root / "native")],
                                         capture_output=True, text=True)
            self.assertEqual(compilation.returncode, 0, compilation.stdout+compilation.stderr)
            output = subprocess.check_output([str(root / "native")],
                                             input="\n".join(" ".join(map(str, query))
                                                             for query in queries).encode())
            offset = 0
            for row in rows:
                size = row["size"][0]*row["size"][1]*3
                for _ in (0, 1):
                    self.assertEqual(hashlib.sha256(output[offset:offset+size]).hexdigest(), row["sha256"], row)
                    offset += size
            self.assertEqual(offset, len(output))
