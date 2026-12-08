"""Original unequal strip regions, RNG lifecycle and skipped video callbacks."""
import hashlib
import json
import math
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

from officertools.engine.common import Job, run_cmd
from officertools.engine.slideshow_effects import preview_frame
from officertools.engine.slideshow_layout import settings as layout_settings
from officertools.engine.slideshow_random import bitmap_seed, prepare
from officertools.engine.slideshow_rules import EFFECTS, RULES, player_geometry
from officertools.engine.slideshow_uneven import UnevenTransition, rectangles
from officertools.engine.slideshow_video import frames
from tests.test_slideshow_random import patterns


def fixture(name="slideshow_original_uneven.json"):
    return json.loads((Path(__file__).parent / "fixtures" / name).read_text())


def rectangle_hash(rows):
    return hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()


class SlideshowUnevenTests(unittest.TestCase):
    fixture_name = "slideshow_original_uneven.json"
    continuous_sequences = 54

    def fixture(self):
        return fixture(self.fixture_name)

    def test_single_draw_rectangles_pixels_and_seed_match_three_originals(self):
        data = self.fixture()
        self.assertEqual(len(data["sources"]), 3)
        images = {}
        try:
            for row in data["records"]:
                size = tuple(row["size"])
                if size not in images:
                    images[size] = patterns(*size)
                copies, seed = rectangles(row["effect"], size, row["progress"]/100, row["seed_before"])
                self.assertEqual(len(copies), row["rectangles_count"], row)
                self.assertEqual(rectangle_hash(copies), row["rectangles_sha256"], row)
                self.assertEqual(seed, row["seed_after"], row)
                state = UnevenTransition(row["effect"], size, row["seed_before"])
                try:
                    with preview_frame(*images[size], row["effect"], row["progress"]/100, state) as actual:
                        self.assertEqual(hashlib.sha256(actual.tobytes()).hexdigest(), row["sha256"], row)
                    self.assertEqual(state.seed, seed, row)
                finally:
                    state.close()
        finally:
            for pair in images.values():
                for image in pair:
                    image.close()

    def test_original_setter_sequences_skip_equal_percent_and_preserve_seed(self):
        for sequence in self.fixture()["sequences"]:
            before, after = patterns(*sequence["size"])
            self.assertEqual(bitmap_seed(after), sequence["initial_seed"])
            state = prepare(sequence["effect"], after)
            try:
                for percent, row in zip(sequence["percentages"], sequence["frames"]):
                    previous_seed, previous_percent = state.seed, state.percent
                    with preview_frame(before, after, sequence["effect"], percent/100, state) as actual:
                        self.assertEqual(hashlib.sha256(actual.tobytes()).hexdigest(), row["sha256"], row)
                    self.assertEqual(state.seed, row["seed_after"], row)
                    self.assertEqual(row["repaint"], percent != previous_percent)
                    if not row["repaint"]:
                        self.assertEqual(state.seed, previous_seed)
            finally:
                state.close()
                before.close()
                after.close()
            self.assertEqual(state.copies, ())

    @unittest.skipUnless(shutil.which("node") and shutil.which("c++"), "Node/C++ unavailable")
    def test_generated_players_match_original_order_and_callback_seeds(self):
        data = self.fixture()
        groups = [dict(effect=row["effect"], size=row["size"], initial_seed=row["seed_before"],
                       percentages=[row["progress"]], frames=[row]) for row in data["records"]]
        groups += data["sequences"]
        self.assert_generated_players(groups)

    @unittest.skipUnless(shutil.which("node") and shutil.which("c++"), "Node/C++ unavailable")
    def test_duration_players_seek_skip_equal_and_reset_match_original_one_percent_sequence(self):
        groups = []
        for sequence in self.fixture()["sequences"]:
            if sequence["percentages"] != list(range(101)):
                continue
            percentages = [50, 50, 10, 0, 99, 25, 100, 0, 1]
            groups.append(dict(sequence, percentages=percentages,
                               frames=[sequence["frames"][percent] for percent in percentages]))
            before, after = patterns(*sequence["size"])
            state = prepare(sequence["effect"], after)
            try:
                for percent, expected in zip(percentages, groups[-1]["frames"]):
                    state.update_duration(percent/100)
                    with preview_frame(before, after, sequence["effect"], percent/100, state) as actual:
                        self.assertEqual(hashlib.sha256(actual.tobytes()).hexdigest(), expected["sha256"])
                    self.assertEqual(state.seed, expected["seed_after"])
                    self.assertEqual(rectangle_hash(state.copies), expected["rectangles_sha256"])
            finally:
                state.close()
                before.close()
                after.close()
        self.assertEqual(len(groups), self.continuous_sequences)
        self.assert_generated_players(groups, duration=True)

    def assert_generated_players(self, groups, duration=False):
        update = "transitionUpdateUnevenDuration" if duration else "transitionUpdateUneven"
        queries = [[EFFECTS.index(group["effect"]), *group["size"], group["initial_seed"],
                    len(group["percentages"]), *group["percentages"]] for group in groups]
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "slideshow_rules.h").write_text(player_geometry("cpp"))
            (root / "uneven.js").write_text(player_geometry("js") + "\nconst queries=" + json.dumps(queries) + """
const chunks=[];
for(const [id,w,h,seed,n,...percentages] of queries){
const plan=transitionPrepareUneven(id,w,h,seed);
for(const p of percentages){
const copies=__UPDATE__(plan,p/100);
const bytes=Buffer.alloc(8+copies.length*16);bytes.writeUInt32LE(plan.seed,0);bytes.writeUInt32LE(copies.length,4);
let offset=8;for(const row of copies)for(const value of row.slice(0,4)){bytes.writeInt32LE(value,offset);offset+=4;}
chunks.push(bytes);}}
process.stdout.write(Buffer.concat(chunks));
""".replace("__UPDATE__", update))
            (root / "uneven.cpp").write_text("""
#include "slideshow_rules.h"
#include <iostream>
void number(uint32_t value){for(int i=0;i<4;++i)std::cout.put(char(value>>(8*i)));}
int main(){int id,w,h,n,p;uint32_t seed;
while(std::cin>>id>>w>>h>>seed>>n){
auto plan=transitionPrepareUneven(id,w,h,seed);
for(int i=0;i<n;++i){std::cin>>p;auto& copies=__UPDATE__(plan,p/100.0);
number(plan.seed);number(copies.size());
for(const auto& row:copies){number(int(row.left));number(int(row.top));number(int(row.right));number(int(row.bottom));}
}}}
""".replace("__UPDATE__", update))
            compiled = subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                                       str(root / "uneven.cpp"), "-o", str(root / "uneven")],
                                      capture_output=True, text=True)
            self.assertEqual(compiled.returncode, 0, compiled.stdout+compiled.stderr)
            javascript = subprocess.check_output(["node", str(root / "uneven.js")])
            native = subprocess.run([str(root / "uneven")],
                                    input="\n".join(" ".join(map(str, row)) for row in queries).encode(),
                                    capture_output=True, check=True).stdout
            self.assertEqual(native, javascript)
            offset = 0
            for group in groups:
                for row in group["frames"]:
                    seed, count = struct.unpack_from("<II", native, offset)
                    offset += 8
                    copies = [struct.unpack_from("<4i", native, offset+index*16) for index in range(count)]
                    offset += count*16
                    self.assertEqual(seed, row["seed_after"], row)
                    self.assertEqual(count, row["rectangles_count"], row)
                    self.assertEqual(rectangle_hash(copies), row["rectangles_sha256"], row)
            self.assertEqual(offset, len(native))

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg unavailable")
    def test_lossless_video_matches_every_original_percentage_in_sequence(self):
        sequences = [row for row in self.fixture()["sequences"] if row["percentages"] == list(range(101))]
        self.assertEqual(len(sequences), self.continuous_sequences)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for sequence in sequences:
                size, effect = tuple(sequence["size"]), sequence["effect"]
                before, after = patterns(*size)
                before.save(root / "before.png")
                after.save(root / "after.png")
                before.close()
                after.close()
                items = [dict(file=root / "before.png", frames=1, **{"transition-frames": 0},
                              effect="cut", edits=[], compression=None),
                         dict(file=root / "after.png", frames=101, **{"transition-frames": 100},
                              effect=effect, edits=[], compression=None)]
                job = Job("slideshow", {}, root)
                video = root / "lossless.mkv"
                run_cmd([shutil.which("ffmpeg"), "-v", "error", "-y", "-f", "rawvideo",
                         "-pixel_format", "rgb24", "-video_size", f"{size[0]}x{size[1]}",
                         "-framerate", "100", "-i", "pipe:0", "-c:v", "ffv1", "-threads", "1", str(video)],
                        input_chunks=frames(job, items, size, layout_settings(job), None, 100))
                decoded = subprocess.check_output([shutil.which("ffmpeg"), "-v", "error", "-i", str(video),
                                                   "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"])
                frame_size = size[0]*size[1]*3
                self.assertEqual(len(decoded), frame_size*102)
                for index, row in enumerate(sequence["frames"]):
                    actual = decoded[(index+1)*frame_size:(index+2)*frame_size]
                    self.assertEqual(hashlib.sha256(actual).hexdigest(), row["sha256"], (effect, size, index))

    def test_video_advances_unsampled_ideal_callbacks_and_releases_region(self):
        verified_effects = {row["effect"] for row in self.fixture()["records"]}
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            before, after = patterns(65, 49)
            before.save(root / "before.png")
            after.save(root / "after.png")
            try:
                for effect, _, _, params in RULES:
                    if effect not in verified_effects:
                        continue
                    with self.subTest(effect=effect):
                        state = prepare(effect, after)
                        expected = []
                        try:
                            for index in range(11):
                                for callback in range(max(1, (index-1)*10+1), min(99, index*10)+1):
                                    state.update(callback/100)
                                with preview_frame(before, after, effect, min(1, index/10), state) as image:
                                    expected.append(image.tobytes())
                            job = Job("slideshow", {}, root)
                            items = [dict(file=root / "before.png", frames=1, **{"transition-frames": 0},
                                          effect="cut", edits=[], compression=None),
                                     dict(file=root / "after.png", frames=11, **{"transition-frames": 10},
                                          effect=effect, edits=[], compression=None,
                                          timing=dict(mode="step", step=1, delay=10, exact=True))]
                            actual = list(frames(job, items, (65, 49), layout_settings(job), None, 10))
                            self.assertEqual(actual[1:], expected)
                        finally:
                            state.close()
                        self.assertEqual(state.copies, ())
            finally:
                before.close()
                after.close()

    def test_duration_video_samples_original_one_percent_sequence_at_any_fps(self):
        for sequence in self.fixture()["sequences"]:
            if sequence["size"] == [65, 49] and sequence["percentages"] == list(range(101)):
                self.assert_duration_sequence_video(sequence)

    def assert_duration_sequence_video(self, sequence):
        effect, size = sequence["effect"], tuple(sequence["size"])
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            before, after = patterns(*size)
            before.save(root / "before.png")
            after.save(root / "after.png")
            before.close()
            after.close()
            for fps in (10, 20, 25, 50, 60):
                with self.subTest(effect=effect, fps=fps):
                    job = Job("slideshow", {}, root)
                    items = [dict(file=root / "before.png", frames=1, **{"transition-frames": 0},
                                  effect="cut", edits=[], compression=None),
                             dict(file=root / "after.png", frames=fps+1, **{"transition-frames": fps},
                                  effect=effect, edits=[], compression=None, timing=dict(mode="duration"))]
                    actual = list(frames(job, items, size, layout_settings(job), None, fps))
                    for index, pixels in enumerate(actual[1:]):
                        percent = math.floor(index*100/fps+.5)
                        self.assertEqual(hashlib.sha256(pixels).hexdigest(),
                                         sequence["frames"][percent]["sha256"], (fps, index, percent))


if __name__ == "__main__":
    unittest.main()
