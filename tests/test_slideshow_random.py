"""Validate original seeded pixels, portable bitmap identity and buffer layouts."""
import hashlib
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from officertools.engine.common import Job
from officertools.engine.slideshow_effects import preview_frame
from officertools.engine.slideshow_layout import settings as layout_settings
from officertools.engine.slideshow_random import RandomTransition, advance_random, bitmap_seed, next_random, prepare
from officertools.engine.slideshow_rules import EFFECTS, player_geometry
from officertools.engine.slideshow_video import frames


def fixture():
    return json.loads((Path(__file__).parent / "fixtures/slideshow_original_random.json").read_text())


def bitmap_records():
    return [row for row in fixture()["records"] if row["seed_kind"] == "bitmap-crc32"]


def patterns(width, height):
    before, after = Image.new("RGB", (width, height)), Image.new("RGB", (width, height))
    before.putdata([((x*17+y*11)%256, (x*3+y*19)%256, (x*13+y*7)%256)
                    for y in range(height) for x in range(width)])
    after.putdata([((x*7+y*23+41)%256, (x*29+y*5+89)%256, (x*11+y*31+173)%256)
                   for y in range(height) for x in range(width)])
    return before, after


class SlideshowRandomTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node") and shutil.which("c++"), "Node/C++ unavailable")
    def test_random_jump_matches_original_repeated_calls_in_three_languages(self):
        queries, expected = [], []
        for initial in (0, 1, 0x80000000, 0xffffffff):
            for count in (0, 1, 2, 3, 31, 1024, 65537):
                seed = initial
                for _ in range(count):
                    _, seed = next_random(seed, 0)
                self.assertEqual(advance_random(initial, count), seed)
                queries.append([initial, count])
                expected.append(seed)
        # Composition also checks jump counters beyond 32 bits.
        for seed in (0, 0xffffffff):
            self.assertEqual(advance_random(seed, (1 << 32)+17),
                             advance_random(advance_random(seed, 1 << 32), 17))
            queries.append([seed, (1 << 32)+17])
            expected.append(advance_random(seed, (1 << 32)+17))
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "jump.js").write_text(player_geometry("js") +
                "\nconsole.log(JSON.stringify(" + json.dumps(queries) +
                ".map(([seed,count])=>transitionRandomAdvance(seed,count))));")
            javascript = json.loads(subprocess.check_output(["node", str(root / "jump.js")], text=True))
            self.assertEqual(javascript, expected)
            (root / "slideshow_rules.h").write_text(player_geometry("cpp"))
            (root / "jump.cpp").write_text("""
#include "slideshow_rules.h"
#include <iostream>
int main(){uint32_t seed;uint64_t count;while(std::cin>>seed>>count)
std::cout<<transitionRandomAdvance(seed,count)<<'\\n';}
""")
            compiled = subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                                       str(root / "jump.cpp"), "-o", str(root / "jump")],
                                      capture_output=True, text=True)
            self.assertEqual(compiled.returncode, 0, compiled.stdout+compiled.stderr)
            native = subprocess.run([str(root / "jump")], input="\n".join(
                " ".join(map(str, row)) for row in queries), capture_output=True, text=True, check=True)
            self.assertEqual(list(map(int, native.stdout.split())), expected)

    @unittest.skipUnless(shutil.which("node") and shutil.which("c++"), "Node/C++ unavailable")
    def test_generated_random_high_word_matches_original_including_zero_limit(self):
        samples = fixture()["random_samples"]
        queries = [[r["seed"], r["limit"]] for r in samples]
        expected = [[r["value"], r["next_seed"]] for r in samples]
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "states.js").write_text(player_geometry("js") +
                "\nconsole.log(JSON.stringify(" + json.dumps(queries) + """.map(([seed,range])=>{
const state={seed};const value=transitionRandomNext(state,range);return [value,state.seed];})));
""")
            actual = json.loads(subprocess.check_output(["node", str(root / "states.js")], text=True))
            self.assertEqual(actual, expected)
            (root / "slideshow_rules.h").write_text(player_geometry("cpp"))
            (root / "states.cpp").write_text("""
#include "slideshow_rules.h"
#include <iostream>
int main(){uint32_t seed;unsigned range;while(std::cin>>seed>>range){
auto value=transitionRandomNext(seed,range);std::cout<<value<<' '<<seed<<'\\n';}}
""")
            compiled = subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                                       str(root / "states.cpp"), "-o", str(root / "states")],
                                      capture_output=True, text=True)
            self.assertEqual(compiled.returncode, 0, compiled.stdout + compiled.stderr)
            result = subprocess.run([str(root / "states")], input="\n".join(
                " ".join(map(str, q)) for q in queries), text=True, capture_output=True, check=True)
            self.assertEqual([[int(v) for v in line.split()] for line in result.stdout.splitlines()], expected)

    def test_seeded_python_pixels_and_random_states_match_original_instructions(self):
        data = fixture()
        for row in data["random_samples"]:
            self.assertEqual(next_random(row["seed"], row["limit"]), (row["value"], row["next_seed"]))
        states = {}
        try:
            for row in data["records"]:
                key = (row["effect"], tuple(row["size"]), row["seed"])
                if key not in states:
                    states[key] = RandomTransition(*key)
                before, after = patterns(*row["size"])
                with states[key].frame(before, after, row["progress"]/100) as actual:
                    self.assertEqual(hashlib.sha256(actual.tobytes()).hexdigest(), row["sha256"], row)
                before.close()
                after.close()
                self.assertEqual(row["saved_seed"], row["restored_seed"])
        finally:
            for state in states.values():
                state.close()

    def test_default_bitmap_seed_and_scrub_reproduce_original_with_same_seed(self):
        for row in reversed(bitmap_records()):
            before, after = patterns(*row["size"])
            self.assertEqual(bitmap_seed(after), row["seed"])
            with preview_frame(before, after, row["effect"], row["progress"]/100) as actual:
                self.assertEqual(hashlib.sha256(actual.tobytes()).hexdigest(), row["sha256"], row)
            before.close()
            after.close()
        # A prepared transition rejects stale dimensions/effects.
        before, after = patterns(31, 19)
        state = prepare("random-squares", after)
        try:
            with self.assertRaisesRegex(ValueError, "效果已改变"):
                preview_frame(before, after, "dissolve", .5, state)
            with self.assertRaisesRegex(ValueError, "尺寸已改变"):
                state.frame(Image.new("RGB", (32, 20)), after, .5)
        finally:
            state.close()
            before.close()
            after.close()

    @unittest.skipUnless(shutil.which("node") and shutil.which("c++"), "Node/C++ unavailable")
    def test_generated_players_match_original_with_rgb_bgra_padding_and_negative_stride(self):
        data = fixture()
        queries = [[EFFECTS.index(r["effect"]), *r["size"], r["progress"]/100, r["seed"], variant]
                   for r in data["records"] for variant in (0, 1)]
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            script = player_geometry("js") + "\nconst queries=" + json.dumps(queries) + """
const chunks=[];
for(const [id,w,h,p,seed,variant] of queries){
const stride=w*4+8,red=variant?0:2,before=new Uint8Array(stride*h),after=new Uint8Array(stride*h);
for(let y=0;y<h;y++)for(let x=0;x<w;x++){
const base=y*stride+x*4,a=[(x*17+y*11)%256,(x*3+y*19)%256,(x*13+y*7)%256];
const b=[(x*7+y*23+41)%256,(x*29+y*5+89)%256,(x*11+y*31+173)%256];
for(let c=0;c<3;c++){before[base+(red===2?2-c:c)]=a[c];after[base+(red===2?2-c:c)]=b[c];}
before[base+3]=(x+y)%256;after[base+3]=(x+2*y)%256;}
const crc=transitionRandomSeed(after,w,h,stride,red);
const plan=transitionPrepareRandom(transitionRandomMode(id),w,h,seed),output=before.slice();
transitionRandomPaint(plan,before,stride,after,stride,output,stride,p,red);
const rgb=new Uint8Array(4+w*h*3);new DataView(rgb.buffer).setUint32(0,crc,true);
for(let y=0;y<h;y++)for(let x=0;x<w;x++)for(let c=0;c<3;c++)
rgb[4+(y*w+x)*3+c]=output[y*stride+x*4+(red===2?2-c:c)];
chunks.push(Buffer.from(rgb));}
process.stdout.write(Buffer.concat(chunks));
"""
            (root / "random.js").write_text(script)
            (root / "slideshow_rules.h").write_text(player_geometry("cpp"))
            source = """
#include "slideshow_rules.h"
#include <iostream>
#include <vector>
int main(){int id,w,h,variant;double p;uint32_t seed;
while(std::cin>>id>>w>>h>>p>>seed>>variant){
int stride=w*4+8,red=variant?0:2;
std::vector<unsigned char> before(stride*h),after(stride*h),output(stride*h);
unsigned char* a0=before.data()+(variant?(h-1)*stride:0);
unsigned char* b0=after.data()+(variant?(h-1)*stride:0);
unsigned char* o0=output.data()+(variant?(h-1)*stride:0);
if(variant)stride=-stride;
for(int y=0;y<h;++y)for(int x=0;x<w;++x){
int a[]={ (x*17+y*11)%256,(x*3+y*19)%256,(x*13+y*7)%256 };
int b[]={ (x*7+y*23+41)%256,(x*29+y*5+89)%256,(x*11+y*31+173)%256 };
for(int c=0;c<3;++c){a0[y*stride+x*4+(red==2?2-c:c)]=a[c];b0[y*stride+x*4+(red==2?2-c:c)]=b[c];}
a0[y*stride+x*4+3]=(x+y)%256;b0[y*stride+x*4+3]=(x+2*y)%256;}
uint32_t crc=transitionRandomSeed(b0,w,h,stride,red);
auto plan=transitionPrepareRandom(transitionRandomMode(id),w,h,seed);
transitionRandomPaint(plan,a0,stride,b0,stride,o0,stride,p,red);
std::vector<char> rgb;rgb.reserve(4+w*h*3);
for(int byte=0;byte<4;++byte)rgb.push_back(char(crc>>(8*byte)));
for(int y=0;y<h;++y)for(int x=0;x<w;++x)for(int c=0;c<3;++c)
rgb.push_back(char(o0[y*stride+x*4+(red==2?2-c:c)]));
std::cout.write(rgb.data(),rgb.size());}}
"""
            (root / "random.cpp").write_text(source)
            compiled = subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                                       str(root / "random.cpp"), "-o", str(root / "random")],
                                      capture_output=True, text=True)
            self.assertEqual(compiled.returncode, 0, compiled.stdout + compiled.stderr)
            results = [subprocess.check_output(["node", str(root / "random.js")]),
                       subprocess.run([str(root / "random")], input="\n".join(
                           " ".join(map(str, q)) for q in queries).encode(),
                           capture_output=True, check=True).stdout]
            self.assertEqual(results[0], results[1])
            for result in results:
                offset = 0
                for row in data["records"]:
                    width, height = row["size"]
                    before, after = patterns(width, height)
                    crc = bitmap_seed(after)
                    before.close()
                    after.close()
                    for _ in (0, 1):
                        size = 4 + width*height*3
                        block = result[offset:offset+size]
                        self.assertEqual(int.from_bytes(block[:4], "little"), crc, row)
                        self.assertEqual(hashlib.sha256(block[4:]).hexdigest(), row["sha256"], row)
                        offset += size
                self.assertEqual(offset, len(result))

    def test_video_reuses_one_plan_per_slide_and_releases_it_on_cancellation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            before, after = patterns(32, 20)
            before.save(root / "before.png")
            after.save(root / "after.png")
            before.close()
            after.close()
            job = Job("slideshow", {}, root)
            items = [dict(file=root / "before.png", frames=1, **{"transition-frames": 0},
                          effect="cut", edits=[], compression=None),
                     dict(file=root / "after.png", frames=101, **{"transition-frames": 100},
                          effect="dissolve", edits=[], compression=None)]
            prepared = []
            def prepare_once(effect, image, checkpoint=None, before=None):
                state = prepare(effect, image, checkpoint, before)
                prepared.append(state)
                return state
            with patch("officertools.engine.slideshow_video.prepare_random", side_effect=prepare_once):
                iterator = frames(job, items, (32, 20), layout_settings(job), None, 100)
                for _ in range(20):
                    next(iterator)
                self.assertEqual(len(prepared), 1)
                self.assertIsNotNone(prepared[0].thresholds)
                iterator.close()
                self.assertIsNone(prepared[0].thresholds)


if __name__ == "__main__":
    unittest.main()
