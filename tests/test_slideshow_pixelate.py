"""Cumulative effect 168 against independently executed shipped instructions."""
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

from officertools.engine.common import Job, run_cmd
from officertools.engine.slideshow_effects import preview_frame
from officertools.engine.slideshow_layout import settings as layout_settings
from officertools.engine.slideshow_pixelate import PixelateTransition, draw, geometry
from officertools.engine.slideshow_random import prepare
from officertools.engine.slideshow_rules import EFFECTS, RULES, player_geometry
from officertools.engine.slideshow_video import frames
from tests.test_slideshow_stretch import patterns

FIXTURES = Path(__file__).parent / "fixtures"


def fixture():
    return json.loads((FIXTURES / "slideshow_original_pixelate_extended.json").read_text())


def canonical_sequences():
    return [row for row in fixture()["sequences"] if row["percentages"] == list(range(101))]


def image_hash(image):
    return hashlib.sha256(image if isinstance(image, bytes) else image.tobytes()).hexdigest()


class PixelateTests(unittest.TestCase):
    def test_forced_original_calls_geometry_blend_and_all_pixels(self):
        data = fixture()
        self.assertEqual(len(data["sources"]), 3)
        self.assertEqual(len({row["sha256"] for row in data["sources"]}), 3)
        for sequence in data["sequences"]:
            before, after = patterns(*sequence["size"])
            current, incoming = np.array(before), np.asarray(after)
            try:
                for row in sequence["frames"]:
                    p = row["progress"]/100
                    area = geometry(before.size, p)
                    for call in row["calls"]:
                        if call["api"] == "MergeTransparent":
                            self.assertEqual([area[key] for key in ("sx", "sy", "sw", "sh")],
                                             call["arguments"][1:])
                            self.assertEqual(area["weight"], (256*call["arguments"][0]+50)//100)
                        elif call["api"] == "StretchBlt":
                            args = call["arguments"]
                            self.assertEqual([area[key] for key in ("dx","dy","dw","dh","sx","sy","sw","sh")],
                                             args[1:5]+args[6:10])
                    draw(current, incoming, p)
                    self.assertEqual(image_hash(current), row["sha256"], (before.size, row["progress"]))
            finally:
                before.close()
                after.close()

    def test_setter_deduplicates_progress_and_preserves_reverse_cumulative_pixels(self):
        for sequence in fixture()["sequences"]:
            percentages = sequence["percentages"]
            if any(a == b for a, b in zip(percentages, percentages[1:])):
                continue
            before, after = patterns(*sequence["size"])
            state = prepare("pixelate", after, before=before)
            try:
                for row in sequence["frames"]:
                    with preview_frame(before, after, "pixelate", row["progress"]/100, state) as image:
                        self.assertEqual(image_hash(image), row["sha256"])
                    retained = state.current
                    state.update(row["progress"]/100)
                    self.assertIs(state.current, retained)
                    self.assertEqual(image_hash(state.current), row["sha256"])
            finally:
                state.close()
                self.assertIsNone(state.original)
                self.assertIsNone(state.current)
                self.assertIsNone(state.incoming)
                before.close()
                after.close()

    def test_duration_replays_every_percent_and_seek_matches_original_continuous_sequence(self):
        for sequence in canonical_sequences():
            before, after = patterns(*sequence["size"])
            state = prepare("pixelate", after, before=before)
            references = {row["progress"]: row["sha256"] for row in sequence["frames"]}
            try:
                for percent in (0, 25, 50, 50, 99, 80, 20, 0, 60, 100):
                    state.update_duration(percent/100)
                    with preview_frame(before, after, "pixelate", percent/100, state) as actual:
                        self.assertEqual(image_hash(actual), references[percent])
                with preview_frame(before, after, "pixelate", .5) as standalone:
                    self.assertEqual(image_hash(standalone), references[50])
            finally:
                state.close()
                before.close()
                after.close()

    def test_local_blend_negative_channels_and_overlap_use_current_source_snapshot(self):
        before, after = patterns(31, 19)
        current, incoming = np.array(before), np.asarray(after)
        try:
            original = current.copy()
            draw(current, incoming, .5)
            self.assertEqual(image_hash(original), "1de36b7b9650c81e62ed7d97b62628d4c82dbf9924728f913bd65987223073b0")
            direct = image_hash(current)
            draw(current, incoming, .5)
            self.assertNotEqual(image_hash(current), direct)
            state = prepare("pixelate", after, before=before)
            try:
                state.update(.5)
                self.assertEqual(image_hash(state.current), direct)
                state.update(.5)
                self.assertEqual(image_hash(state.current), direct)
            finally:
                state.close()
        finally:
            before.close()
            after.close()

    def test_rejects_all_bounded_unsafe_sizes_and_cancellation_releases_arrays(self):
        probes = fixture()["invalid_size_probes"]
        self.assertEqual(len(probes), 21)
        for row in probes:
            self.assertIn(row["stopped_at"], range(41, 60))
            with self.assertRaisesRegex(ValueError, "宽、高均至少为 4"):
                PixelateTransition("pixelate", tuple(row["size"]))
        before, after = patterns(31, 19)
        calls = []
        def checkpoint():
            calls.append(1)
            if len(calls) == 7:
                raise InterruptedError("cancel")
        state = prepare("pixelate", after, checkpoint, before)
        try:
            with self.assertRaises(InterruptedError):
                state.update_duration(.5)
            self.assertEqual(state.percent, 6)
        finally:
            state.close()
            before.close()
            after.close()
        self.assertIsNone(state.current)

    @unittest.skipUnless(shutil.which("node") and shutil.which("c++"), "Node/C++ unavailable")
    def test_generated_js_cpp_forced_and_duration_pixels_match_original_sequences(self):
        sequences = [row for row in fixture()["sequences"] if row["size"] != [403, 201]]
        queries = [0,25,50,50,99,80,20,0,60,100]
        sequences += [dict(size=row["size"],percentages=queries,duration=True,
                           frames=[row["frames"][percent] for percent in queries])
                      for row in canonical_sequences() if row["size"] != [403,201]]
        js = player_geometry("js") + "\nconst sequences=" + json.dumps(sequences) + r"""
const crypto=require('crypto'),result=[];
for(const sequence of sequences){
const [w,h]=sequence.size,before=new Uint8Array(w*h*3),after=new Uint8Array(w*h*3);
for(let y=0;y<h;++y)for(let x=0;x<w;++x){const a=(y*w+x)*3;
before.set([(x*17+y*11)%256,(x*3+y*19)%256,(x*13+y*7)%256],a);
after.set([(x*7+y*23+41)%256,(x*29+y*5+89)%256,(x*11+y*31+173)%256],a);}
const plan=transitionPreparePixelate(w,h,before,3);
for(const percent of sequence.percentages){
if(sequence.duration)transitionUpdatePixelate(plan,after,percent/100,true);
else transitionPixelateDraw(plan,after,percent/100);
result.push(crypto.createHash('sha256').update(plan.current).digest('hex'));}}
console.log(JSON.stringify(result));
"""
        cpp = r"""
#include "slideshow_rules.h"
#include <iostream>
int main(){int w,h,n,duration;
while(std::cin>>w>>h>>n>>duration){
std::vector<unsigned char> before(w*h*3),after(w*h*3);
for(int y=0;y<h;++y)for(int x=0;x<w;++x){int a=(y*w+x)*3;
before[a]=(x*17+y*11)%256;before[a+1]=(x*3+y*19)%256;before[a+2]=(x*13+y*7)%256;
after[a]=(x*7+y*23+41)%256;after[a+1]=(x*29+y*5+89)%256;after[a+2]=(x*11+y*31+173)%256;}
TransitionPixelatePlan plan;
if(!transitionPreparePixelate(plan,w,h,before.data(),w*3,3,3))return 2;
for(int i=0;i<n;++i){int percent;std::cin>>percent;
if(duration){
if(!transitionUpdatePixelate(plan,after.data(),w*3,percent/100.0,true))return 3;
}else if(!transitionPixelateDraw(plan,after.data(),w*3,percent/100.0))return 3;
std::cout.write(reinterpret_cast<const char*>(plan.current.data()),plan.current.size());}
}}
"""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "pixelate.js").write_text(js)
            expected = [row["sha256"] for sequence in sequences for row in sequence["frames"]]
            actual = json.loads(subprocess.check_output(["node", str(root / "pixelate.js")], text=True))
            self.assertEqual(actual, expected)
            (root / "slideshow_rules.h").write_text(player_geometry("cpp"))
            (root / "pixelate.cpp").write_text(cpp)
            compilation = subprocess.run(["c++","-std=c++17","-Wall","-Wextra","-Werror",
                                          str(root / "pixelate.cpp"),"-o",str(root / "pixelate")],
                                         capture_output=True, text=True)
            self.assertEqual(compilation.returncode, 0, compilation.stdout+compilation.stderr)
            queries = [" ".join(map(str, [*row["size"],len(row["percentages"]),int(row.get("duration",False)),*row["percentages"]]))
                       for row in sequences]
            output = subprocess.check_output([str(root / "pixelate")], input="\n".join(queries).encode())
            offset = 0
            for sequence in sequences:
                length = sequence["size"][0]*sequence["size"][1]*3
                for row in sequence["frames"]:
                    self.assertEqual(image_hash(output[offset:offset+length]), row["sha256"])
                    offset += length
            self.assertEqual(offset, len(output))

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg unavailable")
    def test_lossless_video_callback_sampling_replays_unsampled_frames_and_releases_state(self):
        reference = next(row for row in canonical_sequences() if row["size"] == [64, 48])
        hashes = {row["progress"]: row["sha256"] for row in reference["frames"]}
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            before, after = patterns(64, 48)
            before.save(root / "before.png")
            after.save(root / "after.png")
            try:
                for mode, fps, delay in (("duration", 5, 5), ("step", 1, 5), ("step", 20, 5)):
                    count = fps+1
                    timing = dict(mode=mode,step=1,delay=delay,exact=True)
                    items = [dict(file=root/"before.png",frames=1,**{"transition-frames":0},
                                  effect="cut",edits=[],compression=None,timing=timing),
                             dict(file=root/"after.png",frames=count,**{"transition-frames":fps},
                                  effect="pixelate",edits=[],compression=None,timing=timing)]
                    job = Job("slideshow", {}, root)
                    path = root / "video.mkv"
                    run_cmd([shutil.which("ffmpeg"),"-v","error","-y","-f","rawvideo",
                             "-pixel_format","rgb24","-video_size","64x48","-framerate",str(fps),
                             "-i","pipe:0","-c:v","ffv1","-threads","1",str(path)],
                            input_chunks=frames(job,items,before.size,layout_settings(job),None,fps))
                    output = subprocess.check_output([shutil.which("ffmpeg"),"-v","error","-i",str(path),
                                                       "-pix_fmt","rgb24","-f","rawvideo","pipe:1"])
                    length=64*48*3
                    self.assertEqual(len(output), (count+1)*length)
                    for index in range(count):
                        percent = (min(100,index*1000//(fps*delay)) if mode=="step"
                                   else min(100,round(index*100/fps)))
                        self.assertEqual(image_hash(output[(index+1)*length:(index+2)*length]), hashes[percent])
            finally:
                before.close()
                after.close()

    def test_original_id_is_appended_without_changing_existing_ids(self):
        self.assertEqual(EFFECTS.index("pixelate"), 172)
        self.assertEqual(RULES[172][3]["original"], 168)
        self.assertEqual({params["original"] for _,_,_,params in RULES[1:]}, set(range(1,173)))

    @unittest.skipUnless(shutil.which("c++"), "C++ unavailable")
    def test_actual_native_bitmap_helper_preserves_negative_stride_padding_and_unlock(self):
        project = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
        source = (project / "packaging/windows/slideshow_player.cpp").read_text()
        helper = source[source.index("static bool pixelateFrame("):source.index("static void toggleFullscreen(")]
        harness = r"""
#include "slideshow_rules.h"
#include <iostream>
using BYTE=unsigned char;
enum Status{Ok,Error};constexpr int ImageLockModeWrite=2,PixelFormat32bppRGB=3;
struct Rect{Rect(int,int,int,int){};};
struct BitmapData{void* Scan0=nullptr;int Stride=0;};
struct Bitmap{
int w,h,stride,unlocks=0;bool fail=false;std::vector<BYTE> pixels;
Bitmap(int width,int height,bool negative,bool after):w(width),h(height),
stride(negative?-(width*4+7):width*4+7),pixels(size_t(std::abs(stride))*h,0x7d){
for(int y=0;y<h;++y)for(int x=0;x<w;++x){
auto* a=row(y)+x*4;
a[2]=after?(x*7+y*23+41)%256:(x*17+y*11)%256;
a[1]=after?(x*29+y*5+89)%256:(x*3+y*19)%256;
a[0]=after?(x*11+y*31+173)%256:(x*13+y*7)%256;}}
BYTE* row(int y){return pixels.data()+size_t(stride<0?h-y-1:y)*std::abs(stride);}
Status LockBits(Rect*,int,int,BitmapData* data){
if(fail)return Error;data->Scan0=row(0);data->Stride=stride;return Ok;}
Status UnlockBits(BitmapData*){++unlocks;return Ok;}};
static TransitionPixelatePlan pixelatePlan;
__HELPER__
int main(){int w,h,n,negative;
while(std::cin>>w>>h>>n>>negative){
Bitmap before(w,h,negative,false),after(w,h,!negative,true),target(w,h,negative,false);
if(!transitionPreparePixelate(pixelatePlan,w,h,before.row(0),before.stride))return 2;
for(int i=0;i<n;++i){int percent;std::cin>>percent;
if(!transitionUpdatePixelate(pixelatePlan,after.row(0),after.stride,percent/100.0))return 3;
target.unlocks=0;if(!pixelateFrame(target,w,h)||target.unlocks!=1)return 4;
for(int y=0;y<h;++y){
const auto* row=target.row(y);
for(int x=0;x<w;++x){char rgb[]={char(row[x*4+2]),char(row[x*4+1]),char(row[x*4])};
std::cout.write(rgb,3);if(row[x*4+3]!=0x7d)return 5;}
for(int a=w*4;a<std::abs(target.stride);++a)if(row[a]!=0x7d)return 6;
}}
target.fail=true;target.unlocks=0;
if(pixelateFrame(target,w,h)||target.unlocks)return 7;
pixelatePlan={};target.fail=false;
if(pixelateFrame(target,w,h)||target.unlocks)return 8;
}}
""".replace("__HELPER__",helper)
        sequences = [row for row in fixture()["sequences"] if row["size"] in ([31,19],[19,31],[4,31],[31,4])
                     and not any(a==b for a,b in zip(row["percentages"],row["percentages"][1:]))]
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            (root/"slideshow_rules.h").write_text(player_geometry("cpp"))
            (root/"native.cpp").write_text(harness)
            compilation=subprocess.run(["c++","-std=c++17","-Wall","-Wextra","-Werror",
                                         str(root/"native.cpp"),"-o",str(root/"native")],
                                        capture_output=True,text=True)
            self.assertEqual(compilation.returncode,0,compilation.stdout+compilation.stderr)
            queries=[" ".join(map(str,[*row["size"],len(row["percentages"]),negative,*row["percentages"]]))
                     for row in sequences for negative in (0,1)]
            output=subprocess.check_output([str(root/"native")],input="\n".join(queries).encode())
            offset=0
            for row in sequences:
                length=row["size"][0]*row["size"][1]*3
                for _ in (0,1):
                    for frame in row["frames"]:
                        self.assertEqual(image_hash(output[offset:offset+length]),frame["sha256"])
                        offset+=length
            self.assertEqual(offset,len(output))
