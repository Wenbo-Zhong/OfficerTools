"""Original rectangle calls and independent COLORONCOLOR compatibility pixels.

References do not claim Windows GDI execution. JavaScript/C++ are compiled
and compared to those independent samples, including old-image snapshots.
"""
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
from PIL import Image

from officertools.engine.slideshow_effects import preview_frame
from officertools.engine.slideshow_rules import EFFECTS, player_geometry
from officertools.engine.slideshow_stretch import commands, indices

FIXTURES = Path(__file__).parent / "fixtures"


@lru_cache(None)
def stretch_records():
    return json.loads((FIXTURES / "slideshow_original_stretch.json").read_text())["records"]


def patterns(width, height):
    before = Image.new("RGB", (width, height))
    after = Image.new("RGB", before.size)
    before.putdata([((x*17+y*11)%256, (x*3+y*19)%256, (x*13+y*7)%256)
                    for y in range(height) for x in range(width)])
    after.putdata([((x*7+y*23+41)%256, (x*29+y*5+89)%256, (x*11+y*31+173)%256)
                   for y in range(height) for x in range(width)])
    return before, after


class SlideshowStretchTests(unittest.TestCase):
    def test_commands_match_three_originals_quantization_order_and_source_identity(self):
        fixture = json.loads((FIXTURES / "slideshow_original_stretch.json").read_text())
        self.assertEqual(len(fixture["sources"]), 3)
        self.assertEqual({source["records"] for source in fixture["sources"]}, {3960})
        for row in stretch_records():
            if not 0 < row["progress"] < 100:
                continue
            expected = []
            for call in row["calls"]:
                if call["api"] == "BitBlt":
                    _, dx, dy, dw, dh, src, sx, sy, _ = call["arguments"]
                    sw, sh = dw, dh
                else:
                    self.assertEqual(call["api"], "StretchBlt")
                    _, dx, dy, dw, dh, src, sx, sy, sw, sh, _ = call["arguments"]
                expected.append((int(src == 0x2002000), dx, dy, dw, dh, sx, sy, sw, sh))
            with self.subTest(effect=row["effect"], size=row["size"], progress=row["progress"]):
                self.assertEqual(commands(row["effect"], *row["size"], row["progress"]/100),
                                 tuple(expected))

    def test_all_python_pixels_match_independent_original_calls_and_compatibility_oracle(self):
        images = {}
        try:
            for row in stretch_records():
                size = tuple(row["size"])
                if size not in images:
                    images[size] = patterns(*size)
                before, after = images[size]
                with preview_frame(before, after, row["effect"], row["progress"]/100) as actual:
                    self.assertEqual(hashlib.sha256(actual.tobytes()).hexdigest(), row["sha256"],
                                     (row["effect"], size, row["progress"]))
        finally:
            for pair in images.values():
                for image in pair:
                    image.close()

    def test_clipped_axis_indices_match_independently_compiled_c_row_loops(self):
        fixture = json.loads((FIXTURES / "slideshow_coloroncolor_sampling.json").read_text())
        self.assertEqual((fixture["comparisons"], fixture["failures"]), (79200, 0))
        for row in fixture["records"]:
            source, destination = row["source"], row["destination"]
            first, last = row["clip"]
            actual = indices(source, destination, np.arange(first, last), row["horizontal"])
            self.assertEqual(actual.tolist(), row["indices"][first:last], row)
        # Horizontal reduction selects the last column; vertical reduction
        # selects the first row. Pillow's default center samples differ.
        self.assertEqual(indices(4, 2, [0, 1], True).tolist(), [1, 3])
        self.assertEqual(indices(4, 2, [0, 1], False).tolist(), [0, 2])
        self.assertEqual(indices(2, 3, [0, 1, 2], True).tolist(), [0, 0, 1])

    @unittest.skipUnless(shutil.which("node") and shutil.which("c++"), "Node/C++ unavailable")
    def test_generated_js_cpp_rectangles_and_all_rgb_pixels_match_independent_reference(self):
        self.check_generated_pixels(stretch_records())

    def check_generated_pixels(self, records):
        rows = [row for row in records if row["size"] in ([9, 7], [31, 19], [19, 31], [1301, 19], [19, 1301])
                and 0 < row["progress"] < 100]
        queries = []
        for row in rows:
            queries.append([EFFECTS.index(row["effect"]), *row["size"], row["progress"]/100])
        javascript = player_geometry("js") + "\nconst queries=" + json.dumps(queries) + r"""
const crypto=require('crypto');const result=[];
for(const [id,w,h,p] of queries){
const before=new Uint8Array(w*h*3),after=new Uint8Array(w*h*3);
for(let y=0;y<h;++y)for(let x=0;x<w;++x){
let a=(y*w+x)*3;
before.set([(x*17+y*11)%256,(x*3+y*19)%256,(x*13+y*7)%256],a);
after.set([(x*7+y*23+41)%256,(x*29+y*5+89)%256,(x*11+y*31+173)%256],a);}
const output=before.slice();transitionStretchPaint(id,w,h,p,output,before,after,3,3);
result.push({rectangles:transitionStretches(id,w,h,p),hash:crypto.createHash('sha256').update(output).digest('hex')});}
console.log(JSON.stringify(result));
"""
        source = r"""
#include "slideshow_rules.h"
#include <iostream>
int main(){int id,w,h;double p;
while(std::cin>>id>>w>>h>>p){
std::vector<unsigned char> before(w*h*3),after(w*h*3);
for(int y=0;y<h;++y)for(int x=0;x<w;++x){int a=(y*w+x)*3;
before[a]=(x*17+y*11)%256;before[a+1]=(x*3+y*19)%256;before[a+2]=(x*13+y*7)%256;
after[a]=(x*7+y*23+41)%256;after[a+1]=(x*29+y*5+89)%256;after[a+2]=(x*11+y*31+173)%256;}
auto output=before;transitionStretchPaint(id,w,h,p,output.data(),w*3,before.data(),w*3,
after.data(),w*3,3,3);
std::cout.write(reinterpret_cast<const char*>(output.data()),output.size());}}
"""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "stretch.js").write_text(javascript)
            generated = json.loads(subprocess.check_output(["node", str(root / "stretch.js")], text=True))
            for row, actual in zip(rows, generated):
                self.assertEqual(actual["hash"], row["sha256"], row)
                self.assertEqual(actual["rectangles"],
                                 [list(command) for command in commands(row["effect"], *row["size"],
                                                                        row["progress"]/100)])
            self.assertEqual(len(generated), len(rows))
            (root / "slideshow_rules.h").write_text(player_geometry("cpp"))
            (root / "stretch.cpp").write_text(source)
            subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                            str(root / "stretch.cpp"), "-o", str(root / "stretch")],
                           capture_output=True, text=True, check=True)
            native = subprocess.check_output([str(root / "stretch")],
                                             input="\n".join(" ".join(map(str, row))
                                                             for row in queries).encode())
            offset = 0
            for row in rows:
                width, height = row["size"]
                count = width*height*3
                self.assertEqual(hashlib.sha256(native[offset:offset+count]).hexdigest(),
                                 row["sha256"], row)
                offset += count
            self.assertEqual(offset, len(native))

    @unittest.skipUnless(shutil.which("c++"), "C++ unavailable")
    def test_actual_native_bitmap_helper_preserves_snapshot_padding_and_negative_strides(self):
        self.check_native_helper(stretch_records())

    def check_native_helper(self, records):
        project = Path(__file__).resolve().parents[1]
        if getattr(sys, "frozen", False):
            # The source body is bundled explicitly with the frozen check.
            project = Path(sys._MEIPASS)
        player = (project / "packaging/windows/slideshow_player.cpp").read_text()
        helper = player[player.index("static bool stretchFrame("):
                        player.index("static bool regionFrame(")]
        source = r"""
#include "slideshow_rules.h"
#include <iostream>
#include <cstdint>
using BYTE=unsigned char;
enum Status {Ok,Error};constexpr int ImageLockModeRead=1,ImageLockModeWrite=2,PixelFormat32bppRGB=3;
struct Rect{Rect(int,int,int,int){};};
struct BitmapData{void* Scan0=nullptr;int Stride=0;};
struct Bitmap{std::vector<BYTE> pixels;int w,h,stride;bool fail=false;int unlocks=0;
Bitmap(int width,int height,bool negative,bool after):w(width),h(height),stride(negative?-(width*4+7):width*4+7){
pixels.assign(size_t(std::abs(stride))*h,0x7d);
for(int y=0;y<h;++y)for(int x=0;x<w;++x){
size_t a=size_t(stride<0?h-y-1:y)*std::abs(stride)+x*4;
pixels[a+2]=after?(x*7+y*23+41)%256:(x*17+y*11)%256;
pixels[a+1]=after?(x*29+y*5+89)%256:(x*3+y*19)%256;
pixels[a]=after?(x*11+y*31+173)%256:(x*13+y*7)%256;}}
Status LockBits(Rect*,int,int,BitmapData* data){
if(fail){return Error;}data->Scan0=pixels.data()+(stride<0?size_t(h-1)*(-stride):0);
data->Stride=stride;return Ok;}
Status UnlockBits(BitmapData*){++unlocks;return Ok;}};
__HELPER__
int main(){int id,w,h,negative;double p;
while(std::cin>>id>>w>>h>>p>>negative){
Bitmap before(w,h,negative,false),after(w,h,!negative,true);
if(!stretchFrame(before,after,w,h,id,p)||before.unlocks!=1||after.unlocks!=1)return 2;
for(int y=0;y<h;++y){
const auto* row=before.pixels.data()+size_t(before.stride<0?h-y-1:y)*std::abs(before.stride);
for(int x=0;x<w;++x){char rgb[]={char(row[x*4+2]),char(row[x*4+1]),char(row[x*4])};
std::cout.write(rgb,3);
if(row[x*4+3]!=0x7d)return 3;}
for(int a=w*4;a<std::abs(before.stride);++a)if(row[a]!=0x7d)return 4;}
Bitmap failed(w,h,false,false),incoming(w,h,false,true);incoming.fail=true;
if(stretchFrame(failed,incoming,w,h,id,p)||failed.unlocks!=1||incoming.unlocks!=0)return 5;
failed.fail=true;failed.unlocks=0;
if(stretchFrame(failed,incoming,w,h,id,p)||failed.unlocks!=0)return 6;
}}
""".replace("__HELPER__", helper)
        rows = [row for row in records if row["size"] in ([9, 7], [31, 19], [19, 31], [1301, 19], [19, 1301])
                and row["progress"] in (1, 25, 50, 75, 99)]
        queries = [[EFFECTS.index(row["effect"]), *row["size"], row["progress"]/100, negative]
                   for row in rows for negative in (0, 1)]
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "slideshow_rules.h").write_text(player_geometry("cpp"))
            (root / "native.cpp").write_text(source)
            compilation = subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                                          str(root / "native.cpp"), "-o", str(root / "native")],
                                         capture_output=True, text=True)
            self.assertEqual(compilation.returncode, 0, compilation.stdout+compilation.stderr)
            output = subprocess.check_output([str(root / "native")],
                                             input="\n".join(" ".join(map(str, row))
                                                             for row in queries).encode())
            offset = 0
            for row in rows:
                size = row["size"][0]*row["size"][1]*3
                for _ in (0, 1):
                    self.assertEqual(hashlib.sha256(output[offset:offset+size]).hexdigest(), row["sha256"])
                    offset += size
            self.assertEqual(offset, len(output))
