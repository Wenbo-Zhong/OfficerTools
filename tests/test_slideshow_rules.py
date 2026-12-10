"""Compare decoded lossless frames and generated player geometry, including edges."""
import json
import hashlib
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from officertools.engine.slideshow_effects import preview_frame
from officertools.engine.common import Job, run_cmd
from officertools.engine.slideshow_layout import settings as layout_settings
from officertools.engine.slideshow_video import frames
from officertools.engine.slideshow_rules import (
    EFFECTS, FIELDS, RULES, SHAPES, geometry, player_geometry,
)
from tests.test_slideshow_random import bitmap_records
from tests.test_slideshow_stretch import stretch_records
from tests.test_slideshow_polygon import polygon_records
from tests.test_slideshow_rounded import rounded_records
from tests.test_slideshow_rotation import rotation_records, canonical
from tests.test_slideshow_pivot import pivot_records
from tests.test_slideshow_curl import curl_records


def original_records():
    return json.loads((Path(__file__).parent /
                       "fixtures/slideshow_original_picshow.json").read_text())["records"]

def region_records():
    return [row for name in ("slideshow_original_blinds.json", "slideshow_original_rectangular.json",
                            "slideshow_original_bars.json", "slideshow_original_intersection.json")
            for row in json.loads((Path(__file__).parent / "fixtures" / name).read_text())["records"]]


class SlideshowRulesTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node") and shutil.which("c++"), "Node/C++ unavailable")
    def test_generated_fade_channels_match_original_loop_all_byte_pairs(self):
        fixture = json.loads((Path(__file__).parent /
                              "fixtures/slideshow_original_picshow.json").read_text())
        samples = fixture["fade_channels"]
        before = Image.new("RGB", (256, 256))
        after = Image.new("RGB", before.size)
        before.putdata([(a, 255-a, (a*17) % 256) for a in range(256) for b in range(256)])
        after.putdata([(b, 255-b, (b*31) % 256) for a in range(256) for b in range(256)])
        for sample in samples:
            with preview_frame(before, after, "fade", sample["progress"]/100) as actual:
                self.assertEqual(hashlib.sha256(actual.tobytes()).hexdigest(), sample["sha256"])
        percentages = [sample["progress"] for sample in samples]
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            javascript = player_geometry("js") + "\nconst percentages=" + json.dumps(percentages) + """
const size=2+256*256*3,output=new Uint8Array(size*percentages.length);
let offset=0;
for(const percent of percentages){const weight=transitionFadeWeight(percent/100);
output[offset++]=weight&255;output[offset++]=weight>>8;
for(let a=0;a<256;a++)for(let b=0;b<256;b++){
output[offset++]=transitionFadeChannel(a,b,weight);
output[offset++]=transitionFadeChannel(255-a,255-b,weight);
output[offset++]=transitionFadeChannel(a*17%256,b*31%256,weight);}}
process.stdout.write(Buffer.from(output));
"""
            (root / "fade.js").write_text(javascript)
            (root / "slideshow_rules.h").write_text(player_geometry("cpp"))
            source = """
#include "slideshow_rules.h"
#include <iostream>
#include <vector>
int main(){const int percentages[]={__PERCENTAGES__};
for(int percent:percentages){int weight=transitionFadeWeight(percent/100.0);
std::vector<char> out;out.reserve(2+256*256*3);
out.push_back(char(weight&255));out.push_back(char(weight>>8));
for(int a=0;a<256;++a)for(int b=0;b<256;++b){
out.push_back(char(transitionFadeChannel(a,b,weight)));
out.push_back(char(transitionFadeChannel(255-a,255-b,weight)));
out.push_back(char(transitionFadeChannel(a*17%256,b*31%256,weight)));}
std::cout.write(out.data(),out.size());}}
""".replace("__PERCENTAGES__", ",".join(map(str, percentages)))
            (root / "fade.cpp").write_text(source)
            compiled = subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                                       str(root / "fade.cpp"), "-o", str(root / "fade")],
                                      capture_output=True, text=True)
            self.assertEqual(compiled.returncode, 0, compiled.stdout + compiled.stderr)
            for command in (["node", str(root / "fade.js")], [str(root / "fade")]):
                output = subprocess.check_output(command)
                size = 2 + 256*256*3
                self.assertEqual(len(output), size*len(samples))
                for index, sample in enumerate(samples):
                    block = output[index*size:(index+1)*size]
                    self.assertEqual(int.from_bytes(block[:2], "little"), sample["weight"])
                    self.assertEqual(hashlib.sha256(block[2:]).hexdigest(), sample["sha256"])

    def test_confirmed_effects_match_original_instruction_pixels(self):
        failures = []
        for row in original_records():
            width, height = row["size"]
            before = Image.new("RGB", (width, height))
            after = Image.new("RGB", before.size)
            before.putdata([((x*17+y*11)%256, (x*3+y*19)%256, (x*13+y*7)%256)
                            for y in range(height) for x in range(width)])
            after.putdata([((x*7+y*23+41)%256, (x*29+y*5+89)%256, (x*11+y*31+173)%256)
                           for y in range(height) for x in range(width)])
            # Reconstruct recorded original BitBlt calls without product geometry.
            reference = before.copy()
            exclusion = None
            if row["effect"] == "fade":
                weight = (256*row["progress"]+50)//100
                reference.putdata([tuple(a + (weight*(b-a))//256 for a, b in zip(old, new))
                                   for old, new in zip(before.getdata(), after.getdata())])
            for command in ([] if row["effect"] == "fade" else row["calls"]):
                if command["api"] == "ExcludeClipRect":
                    handle, *exclusion = command["arguments"]
                    self.assertEqual(handle, 0x2002000)
                    continue
                if command["api"] == "SelectClipRgn":
                    self.assertEqual(command["arguments"], [0x2002000, 0])
                    exclusion = None
                    continue
                self.assertEqual(command["api"], "BitBlt")
                dest, x, y, w, h, src, sx, sy, operation = command["arguments"]
                self.assertEqual((dest, operation), (0x2002000, 0xcc0020))
                self.assertIn(src, (0x2002000, 0x2003000))
                source = after if src == 0x2003000 else reference.copy()
                left, top = max(0, x, x-sx), max(0, y, y-sy)
                right, bottom = min(width, x+w, x+width-sx), min(height, y+h, y+height-sy)
                if left < right and top < bottom:
                    previous = reference.copy() if exclusion else None
                    reference.paste(source.crop((sx+left-x, sy+top-y,
                                                sx+right-x, sy+bottom-y)), (left, top))
                    if exclusion:
                        l, t, r, b = exclusion
                        box = max(0, l), max(0, t), min(width, r), min(height, b)
                        if box[0] < box[2] and box[1] < box[3]:
                            reference.paste(previous.crop(box), box[:2])
            self.assertEqual(hashlib.sha256(reference.tobytes()).hexdigest(), row["sha256"])
            actual = preview_frame(before, after, row["effect"], row["progress"]/100)
            if actual.tobytes() != reference.tobytes():
                failures.append((row["effect"], row["size"], row["progress"]))
        self.assertEqual(failures, [], f"{len(failures)} original pixel samples differ")

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg unavailable")
    def test_lossless_all_pixels_at_odd_even_sizes_and_progress_boundaries(self):
        snapshots = json.loads((Path(__file__).parent /
                                "fixtures/slideshow_transition_pixels.json").read_text())
        expected_hashes = {(tuple(item["size"]), item["effect"]): item["sha256"]
                           for item in snapshots["samples"]}
        original_hashes = {(tuple(row["size"]), row["effect"], row["progress"]): row["sha256"]
                           for row in original_records() + region_records() + bitmap_records() + stretch_records() + polygon_records() + rounded_records() + list(filter(canonical, rotation_records())) + pivot_records() + curl_records()}
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for width, height in ((65, 49), (64, 48), (2, 2)):
                # Distinct pixels expose accidental sampling from shifted A/B.
                before = Image.new("RGB", (width, height))
                after = Image.new("RGB", before.size)
                before.putdata([((x*17+y*11)%256, (x*3+y*19)%256, (x*13+y*7)%256)
                                for y in range(height) for x in range(width)])
                after.putdata([((x*7+y*23+41)%256, (x*29+y*5+89)%256, (x*11+y*31+173)%256)
                               for y in range(height) for x in range(width)])
                before.save(root / "before.png")
                after.save(root / "after.png")
                frame_size = width * height * 3
                for effect in EFFECTS:
                    # Advancing uneven effects have their own original callback
                    # sequence and lossless reference in test_slideshow_uneven.
                    if RULES[EFFECTS.index(effect)][3].get("uneven") or effect == "pixelate":
                        continue
                    job = Job("slideshow", {}, root)
                    items = [dict(file=root / "before.png", frames=1, **{"transition-frames": 0},
                                  effect="cut", edits=[], compression=None),
                             dict(file=root / "after.png", frames=101, **{"transition-frames": 100},
                                  effect=effect, edits=[], compression=None)]
                    # Encode the production iterator losslessly, then decode it.
                    # Preserve the old FFmpeg hashes. Only effects independently
                    # verified against original instructions migrate references.
                    video = root / "lossless.mkv"
                    run_cmd([shutil.which("ffmpeg"), "-v", "error", "-y", "-f", "rawvideo",
                             "-pixel_format", "rgb24", "-video_size", f"{width}x{height}",
                             "-framerate", "100", "-i", "pipe:0", "-c:v", "ffv1", "-threads", "1",
                             str(video)], input_chunks=frames(job, items, before.size,
                                                              layout_settings(job), None, 100))
                    decoded = subprocess.check_output(
                        [shutil.which("ffmpeg"), "-v", "error", "-i", str(video),
                         "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"])
                    self.assertEqual(len(decoded), 102 * frame_size, effect)
                    for sample, frame in enumerate(snapshots["progress_frames"]):
                        with self.subTest(size=before.size, effect=effect, frame=frame):
                            actual = decoded[(frame+1)*frame_size:(frame+2)*frame_size]
                            expected = preview_frame(before, after, effect, frame/100).tobytes()
                            self.assertEqual(actual, expected)
                            key = (before.size, effect, frame)
                            reference = (original_hashes[key] if key in original_hashes else
                                         expected_hashes[(before.size, effect)][sample])
                            self.assertEqual(hashlib.sha256(actual).hexdigest(), reference)

    @unittest.skipUnless(shutil.which("node") and shutil.which("c++"), "Node/C++ unavailable")
    def test_generated_js_and_cpp_geometry_against_python_and_each_other(self):
        queries, expected = [], []
        for width, height in ((1, 1), (2, 2), (65, 49), (64, 48), (1920, 1080)):
            for index, (effect, _, _, params) in enumerate(RULES):
                for progress in (.001, .004999, .005, .005001, .1, .25, .495, .5, .75, .99, .995):
                    values = geometry(effect, width, height, progress)
                    row = [values[key] for key in FIELDS] + [
                        values["amount"], SHAPES.index(params.get("shape", "")),
                        int(bool(params.get("closing"))), int(values["multiple"])]
                    queries.append([index, width, height, progress])
                    copies = values.get("copies", ())
                    expected.append(row + [len(copies)] + [value for command in copies for value in command])
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            script = player_geometry("js") + "\nconst queries=" + json.dumps(queries) + """
const result=queries.map(([id,w,h,p])=>{
const g=transitionGeometry(id,w,h,p);g[10]=Number(g[10]);g[11]=Number(g[11]);
const copies=transitionCopies(id,w,h,p);g.push(copies.length,...copies.flat());
return g;});console.log(JSON.stringify(result));
"""
            (root / "rules.js").write_text(script)
            javascript = json.loads(subprocess.check_output(["node", str(root / "rules.js")], text=True))
            self.assertEqual(javascript, expected)
            (root / "slideshow_rules.h").write_text(player_geometry("cpp"))
            source = """
#include "slideshow_rules.h"
#include <iostream>
#include <iomanip>
#include <set>
int main(){int id,w,h;double p;std::cout<<std::setprecision(17);
while(std::cin>>id>>w>>h>>p){auto g=transitionGeometry(id,w,h,p);
std::cout<<g.bx<<' '<<g.by<<' '<<g.ax<<' '<<g.ay<<' '<<g.left<<' '<<g.top<<' '
<<g.right<<' '<<g.bottom<<' '<<g.amount<<' '<<g.shape<<' '<<g.closing<<' '<<g.multiple;
auto copies=transitionCopies(id,w,h,p);std::cout<<' '<<copies.size();
for(const auto& area:copies)std::cout<<' '<<area.left<<' '<<area.top<<' '<<area.right<<' '
<<area.bottom<<' '<<area.ax<<' '<<area.ay;
std::cout<<'\\n';}}
"""
            (root / "probe.cpp").write_text(source)
            compiled = subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                                       str(root / "probe.cpp"), "-o", str(root / "probe")],
                                      capture_output=True, text=True)
            self.assertEqual(compiled.returncode, 0, compiled.stdout + compiled.stderr)
            result = subprocess.run([str(root / "probe")], input="\n".join(
                " ".join(map(str, query)) for query in queries), text=True, capture_output=True, check=True)
            native = [[float(value) for value in line.split()] for line in result.stdout.splitlines()]
            self.assertEqual(native, expected)
