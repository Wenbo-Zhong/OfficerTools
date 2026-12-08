"""Original rounded calls and independent integer pixels across all players."""
import hashlib
import json
import shutil
import subprocess
import tempfile
import unittest
from functools import lru_cache
from pathlib import Path

from officertools.engine.slideshow_effects import preview_frame
from officertools.engine.slideshow_rules import EFFECTS, player_geometry
from officertools.engine.slideshow_rounded import regions, rectangles
from tests import test_slideshow_polygon as polygon_checks
from tests.test_slideshow_stretch import patterns

FIXTURES = Path(__file__).parent / "fixtures"


@lru_cache(None)
def rounded_records():
    return json.loads((FIXTURES / "slideshow_original_rounded.json").read_text())["records"]


class SlideshowRoundedTests(unittest.TestCase):
    def test_region_calls_match_each_of_three_shipped_originals(self):
        fixture = json.loads((FIXTURES / "slideshow_original_rounded.json").read_text())
        self.assertEqual(len(fixture["sources"]), 3)
        self.assertEqual({source["records"] for source in fixture["sources"]}, {1485})
        for row in rounded_records():
            if not 0 < row["progress"] < 100:
                continue
            shapes, full, xor = regions(row["effect"], *row["size"], row["progress"]/100)
            with self.subTest(effect=row["effect"], size=row["size"], progress=row["progress"]):
                self.assertEqual(([list(shape) for shape in shapes], full, xor),
                                 (row["rounded"], row["full"], row["xor"]))

    def test_all_python_rgb_pixels_match_independent_rounded_oracle(self):
        images = {}
        try:
            for row in rounded_records():
                size = tuple(row["size"])
                if size not in images:
                    images[size] = patterns(*size)
                with preview_frame(*images[size], row["effect"], row["progress"]/100) as actual:
                    self.assertEqual(hashlib.sha256(actual.tobytes()).hexdigest(), row["sha256"], row)
        finally:
            for pair in images.values():
                for image in pair:
                    image.close()

    def test_rounded_recurrence_matches_independent_degenerate_and_reversed_regions(self):
        fixture = json.loads((FIXTURES / "slideshow_rounded_sampling.json").read_text())
        self.assertEqual((fixture["comparisons"], fixture["failures"]), (11086, 0))
        for row in fixture["records"]:
            width, height = row["size"]
            output = bytearray(width*height)
            for l, t, r, b in rectangles(row["arguments"]):
                for y in range(max(0, t), min(height, b)):
                    left, right = max(0, l), min(width, r)
                    if left < right:
                        output[y*width+left:y*width+right] = b"\1"*(right-left)
            self.assertEqual(hashlib.sha256(output).hexdigest(), row["sha256"], row)

    @unittest.skipUnless(shutil.which("node") and shutil.which("c++"), "Node/C++ unavailable")
    def test_generated_js_cpp_calls_and_rgb_match_independent_reference(self):
        rows = [row for row in rounded_records() if row["size"] in ([9, 7], [31, 19], [19, 31])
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
result.push({rounded:transitionRoundedRegions(id,w,h,p),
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
            (root / "rounded.js").write_text(javascript)
            results = json.loads(subprocess.check_output(["node", str(root / "rounded.js")], text=True))
            self.assertEqual(len(results), len(rows))
            for row, result in zip(rows, results):
                self.assertEqual(result["rounded"], row["rounded"], row)
                self.assertEqual(result["hash"], row["sha256"], row)
            (root / "slideshow_rules.h").write_text(player_geometry("cpp"))
            (root / "rounded.cpp").write_text(cpp)
            compilation = subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                                          str(root / "rounded.cpp"), "-o", str(root / "rounded")],
                                         capture_output=True, text=True)
            self.assertEqual(compilation.returncode, 0, compilation.stdout+compilation.stderr)
            output = subprocess.check_output([str(root / "rounded")],
                                             input="\n".join(" ".join(map(str, query))
                                                             for query in queries).encode())
            offset = 0
            for row in rows:
                size = row["size"][0]*row["size"][1]*3
                self.assertEqual(hashlib.sha256(output[offset:offset+size]).hexdigest(), row["sha256"], row)
                offset += size
            self.assertEqual(offset, len(output))

    @unittest.skipUnless(shutil.which("c++"), "C++ unavailable")
    def test_actual_native_region_helper_preserves_stride_padding_and_lock_release(self):
        polygon_checks.SlideshowPolygonTests().check_native_helper(rounded_records())
