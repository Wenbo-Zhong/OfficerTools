"""Original x87 polygon vertices and image-dependent rotation direction."""
import hashlib
import json
import shutil
import struct
import subprocess
import tempfile
import unittest
from functools import lru_cache
from pathlib import Path

from officertools.engine.slideshow_effects import preview_frame
from officertools.engine.slideshow_polygon import polygons
from officertools.engine.slideshow_rules import EFFECTS, player_geometry
from tests import test_slideshow_polygon as polygon_checks
from tests.test_slideshow_stretch import patterns

FIXTURES = Path(__file__).parent / "fixtures"


@lru_cache(None)
def rotation_records():
    return json.loads((FIXTURES / "slideshow_original_rotations.json").read_text())["records"]


def canonical(row):
    return row["original_style"] in (144, 145) or row["identity"] == "bitmap-crc32"


class SlideshowRotationTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node") and shutil.which("c++"), "Node/C++ unavailable")
    def test_all_percentages_and_large_dimensions_match_original_vertices_in_three_players(self):
        fixture = json.loads((FIXTURES / "slideshow_rotation_geometry.json").read_text())
        self.assertEqual((len(fixture["sources"]), fixture["failures"]), (3, 0))
        self.assertEqual({source["records"] for source in fixture["sources"]}, {7920})
        from officertools.engine.slideshow_rotation import EFFECTS as ROTATIONS
        identifiers = {number: EFFECTS.index(name) for name, _, number in ROTATIONS}
        rows = fixture["records"]
        queries = [[identifiers[row["original_style"]], *row["size"],
                    row["progress"]/100, row["handle"]] for row in rows]
        for row, (identifier, width, height, progress, parity) in zip(rows, queries):
            shapes, _, _ = polygons(EFFECTS[identifier], width, height, progress, parity)
            values = [value for shape in shapes for point in shape for value in point]
            raw = struct.pack("<"+"i"*len(values), *values)
            self.assertEqual(hashlib.sha256(raw).hexdigest(), row["sha256"], row)
        javascript = player_geometry("js") + "\nconst queries=" + json.dumps(queries) + r"""
const crypto=require('crypto');
console.log(JSON.stringify(queries.map(([id,w,h,p,parity])=>{
const values=transitionPolygons(id,w,h,p,parity).flat(2),raw=Buffer.alloc(values.length*4);
values.forEach((value,index)=>raw.writeInt32LE(value,index*4));
return crypto.createHash('sha256').update(raw).digest('hex');})));
"""
        cpp = r"""
#include "slideshow_rules.h"
#include <iostream>
int main(){int id,w,h,parity;double p;while(std::cin>>id>>w>>h>>p>>parity)
for(const auto& shape:transitionPolygons(id,w,h,p,parity))for(const auto& point:shape){
const int32_t coordinates[]={point.x,point.y};
std::cout.write(reinterpret_cast<const char*>(coordinates),sizeof(coordinates));}}
"""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "vertices.js").write_text(javascript)
            hashes = json.loads(subprocess.check_output(["node", str(root / "vertices.js")], text=True))
            self.assertEqual(hashes, [row["sha256"] for row in rows])
            (root / "slideshow_rules.h").write_text(player_geometry("cpp"))
            (root / "vertices.cpp").write_text(cpp)
            compilation = subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                                          str(root / "vertices.cpp"), "-o", str(root / "vertices")],
                                         capture_output=True, text=True)
            self.assertEqual(compilation.returncode, 0, compilation.stdout+compilation.stderr)
            output = subprocess.check_output([str(root / "vertices")],
                                             input="\n".join(" ".join(map(str, query))
                                                             for query in queries).encode())
            offset = 0
            for row in rows:
                size = row["points"]*8
                self.assertEqual(hashlib.sha256(output[offset:offset+size]).hexdigest(), row["sha256"], row)
                offset += size
            self.assertEqual(offset, len(output))

    def test_vertices_match_original_x87_for_both_handle_directions(self):
        fixture = json.loads((FIXTURES / "slideshow_original_rotations.json").read_text())
        self.assertEqual(len(fixture["sources"]), 3)
        self.assertEqual({source["records"] for source in fixture["sources"]}, {1485})
        for row in rotation_records():
            if not 0 < row["progress"] < 100:
                continue
            shapes, full, xor = polygons(row["effect"], *row["size"], row["progress"]/100, row["handle"]&1)
            self.assertEqual(([list(map(list, shape)) for shape in shapes], full, xor),
                             (row["polygons"], row["full"], row["xor"]), row)

    def test_all_canonical_python_rgb_pixels_match_original_compatibility_reference(self):
        images = {}
        try:
            for row in filter(canonical, rotation_records()):
                size = tuple(row["size"])
                if size not in images:
                    images[size] = patterns(*size)
                with preview_frame(*images[size], row["effect"], row["progress"]/100) as actual:
                    self.assertEqual(hashlib.sha256(actual.tobytes()).hexdigest(), row["sha256"], row)
        finally:
            for pair in images.values():
                for image in pair:
                    image.close()

    @unittest.skipUnless(shutil.which("node") and shutil.which("c++"), "Node/C++ unavailable")
    def test_generated_js_cpp_vertices_pixels_and_image_identity(self):
        rows = [row for row in rotation_records() if row["size"] in ([9, 7], [31, 19], [19, 31])
                and 0 < row["progress"] < 100]
        queries = [[EFFECTS.index(row["effect"]), *row["size"], row["progress"]/100,
                    row["handle"]&1, int(canonical(row))] for row in rows]
        javascript = player_geometry("js") + "\nconst queries=" + json.dumps(queries) + r"""
const crypto=require('crypto'),result=[];
for(const [id,w,h,p,parity,canonical] of queries){
const before=new Uint8Array(w*h*3),after=new Uint8Array(w*h*3);
for(let y=0;y<h;++y)for(let x=0;x<w;++x){let a=(y*w+x)*3;
before.set([(x*17+y*11)%256,(x*3+y*19)%256,(x*13+y*7)%256],a);
after.set([(x*7+y*23+41)%256,(x*29+y*5+89)%256,(x*11+y*31+173)%256],a);}
const output=before.slice(),mask=transitionPolygonMask(id,w,h,p,parity);
for(let i=0;i<mask.length;++i)if(mask[i])output.set(after.subarray(i*3,i*3+3),i*3);
if(canonical){const painted=before.slice();transitionRegionPaint(id,w,h,p,painted,after,3,3);
if(!painted.every((v,i)=>v===output[i]))throw Error('Image identity differs');}
result.push({polygons:transitionPolygons(id,w,h,p,parity),
hash:crypto.createHash('sha256').update(output).digest('hex')});}
console.log(JSON.stringify(result));
"""
        cpp = r"""
#include "slideshow_rules.h"
#include <iostream>
int main(){int id,w,h,parity,canonical;double p;while(std::cin>>id>>w>>h>>p>>parity>>canonical){
std::vector<unsigned char> before(w*h*3),after(w*h*3);
for(int y=0;y<h;++y)for(int x=0;x<w;++x){int a=(y*w+x)*3;
before[a]=(x*17+y*11)%256;before[a+1]=(x*3+y*19)%256;before[a+2]=(x*13+y*7)%256;
after[a]=(x*7+y*23+41)%256;after[a+1]=(x*29+y*5+89)%256;after[a+2]=(x*11+y*31+173)%256;}
auto out=before,mask=transitionPolygonMask(id,w,h,p,parity);
for(size_t i=0;i<mask.size();++i)if(mask[i])for(int c=0;c<3;++c)out[i*3+c]=after[i*3+c];
if(canonical){auto painted=before;transitionRegionPaint(id,w,h,p,painted.data(),w*3,after.data(),w*3,3,3);
if(painted!=out)return 7;}
std::cout.write(reinterpret_cast<const char*>(out.data()),out.size());}}
"""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "rotation.js").write_text(javascript)
            results = json.loads(subprocess.check_output(["node", str(root / "rotation.js")], text=True))
            self.assertEqual(len(results), len(rows))
            for row, result in zip(rows, results):
                self.assertEqual(result["polygons"], row["polygons"], row)
                self.assertEqual(result["hash"], row["sha256"], row)
            (root / "slideshow_rules.h").write_text(player_geometry("cpp"))
            (root / "rotation.cpp").write_text(cpp)
            compilation = subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                                          str(root / "rotation.cpp"), "-o", str(root / "rotation")],
                                         capture_output=True, text=True)
            self.assertEqual(compilation.returncode, 0, compilation.stdout+compilation.stderr)
            output = subprocess.check_output([str(root / "rotation")],
                                             input="\n".join(" ".join(map(str, query))
                                                             for query in queries).encode())
            offset = 0
            for row in rows:
                size = row["size"][0]*row["size"][1]*3
                self.assertEqual(hashlib.sha256(output[offset:offset+size]).hexdigest(), row["sha256"], row)
                offset += size
            self.assertEqual(offset, len(output))

    @unittest.skipUnless(shutil.which("c++"), "C++ unavailable")
    def test_actual_native_region_helper_checks_bgra_crc_and_releases_locks(self):
        polygon_checks.SlideshowPolygonTests().check_native_helper(
            [row for row in rotation_records() if canonical(row)])
