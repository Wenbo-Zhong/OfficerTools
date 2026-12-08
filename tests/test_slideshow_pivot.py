"""Original fixed-point pivot pixels in Python, generated players and native helper."""
import hashlib
import json
import shutil
import subprocess
import tempfile
import unittest
from functools import lru_cache
from pathlib import Path

from officertools.engine.slideshow_effects import preview_frame
from officertools.engine.slideshow_pivot import parameters
from officertools.engine.slideshow_rules import EFFECTS, player_geometry
from tests import test_slideshow_polygon as polygon_checks
from tests.test_slideshow_stretch import patterns


@lru_cache(None)
def pivot_records():
    return json.loads((Path(__file__).parent /
                       "fixtures/slideshow_original_pivot.json").read_text())["records"]


class SlideshowPivotTests(unittest.TestCase):
    def test_all_original_integer_percent_coefficients_and_rgb_pixels(self):
        fixture = json.loads((Path(__file__).parent /
                              "fixtures/slideshow_original_pivot.json").read_text())
        self.assertEqual(len(fixture["sources"]), 3)
        self.assertEqual({source["records"] for source in fixture["sources"]}, {2828})
        images = {}
        try:
            for row in pivot_records():
                size = tuple(row["size"])
                if size not in images:
                    images[size] = patterns(*size)
                if row["coefficients"] is not None:
                    values = parameters(row["original_style"], *size, row["progress"]/100)
                    self.assertEqual([values["sine"], values["cosine"]], row["coefficients"], row)
                with preview_frame(*images[size], row["effect"], row["progress"]/100) as image:
                    self.assertEqual(hashlib.sha256(image.tobytes()).hexdigest(), row["sha256"], row)
        finally:
            for pair in images.values():
                for image in pair:
                    image.close()

    @unittest.skipUnless(shutil.which("node") and shutil.which("c++"), "Node/C++ unavailable")
    def test_generated_js_cpp_sample_all_integer_percent_pixels(self):
        rows = [row for row in pivot_records()
                if row["size"] in ([9, 7], [31, 19], [19, 31]) and 0 < row["progress"] < 100]
        queries = [[EFFECTS.index(row["effect"]), *row["size"], row["progress"]/100] for row in rows]
        javascript = player_geometry("js") + "\nconst queries=" + json.dumps(queries) + r"""
const crypto=require('crypto'),result=[];
for(const [id,w,h,p] of queries){
const before=new Uint8Array(w*h*3),after=new Uint8Array(w*h*3);
for(let y=0;y<h;++y)for(let x=0;x<w;++x){let a=(y*w+x)*3;
before.set([(x*17+y*11)%256,(x*3+y*19)%256,(x*13+y*7)%256],a);
after.set([(x*7+y*23+41)%256,(x*29+y*5+89)%256,(x*11+y*31+173)%256],a);}
transitionRegionPaint(id,w,h,p,before,after,3,3);
result.push(crypto.createHash('sha256').update(before).digest('hex'));}
console.log(JSON.stringify(result));
"""
        cpp = r"""
#include "slideshow_rules.h"
#include <iostream>
int main(){int id,w,h;double p;while(std::cin>>id>>w>>h>>p){
std::vector<unsigned char> before(w*h*3),after(w*h*3);
for(int y=0;y<h;++y)for(int x=0;x<w;++x){int a=(y*w+x)*3;
before[a]=(x*17+y*11)%256;before[a+1]=(x*3+y*19)%256;before[a+2]=(x*13+y*7)%256;
after[a]=(x*7+y*23+41)%256;after[a+1]=(x*29+y*5+89)%256;after[a+2]=(x*11+y*31+173)%256;}
transitionRegionPaint(id,w,h,p,before.data(),w*3,after.data(),w*3,3,3);
std::cout.write(reinterpret_cast<const char*>(before.data()),before.size());}}
"""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "pivot.js").write_text(javascript)
            hashes = json.loads(subprocess.check_output(["node", str(root / "pivot.js")], text=True))
            self.assertEqual(hashes, [row["sha256"] for row in rows])
            (root / "slideshow_rules.h").write_text(player_geometry("cpp"))
            (root / "pivot.cpp").write_text(cpp)
            compiled = subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                                       str(root / "pivot.cpp"), "-o", str(root / "pivot")],
                                      capture_output=True, text=True)
            self.assertEqual(compiled.returncode, 0, compiled.stdout+compiled.stderr)
            output = subprocess.check_output([str(root / "pivot")],
                                             input="\n".join(" ".join(map(str, query))
                                                             for query in queries).encode())
            offset = 0
            for row in rows:
                size = row["size"][0]*row["size"][1]*3
                self.assertEqual(hashlib.sha256(output[offset:offset+size]).hexdigest(), row["sha256"], row)
                offset += size
            self.assertEqual(offset, len(output))

    @unittest.skipUnless(shutil.which("c++"), "C++ unavailable")
    def test_actual_native_region_helper_preserves_bgra_stride_padding_and_locks(self):
        polygon_checks.SlideshowPolygonTests().check_native_helper(pivot_records())
