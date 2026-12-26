import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from tests.slideshow_cpp import compile_harness

from officertools.engine.common import Job, find_tool, run_cmd
from officertools.engine.slideshow_effects import settings, slides
from officertools.engine.slideshow_project import save_project, load_project
from officertools.engine.slideshow_rules import advance, player_geometry
from officertools.engine.slideshow_timing import TransitionClock, settings as timing_settings

ROOT = Path(__file__).resolve().parents[1]


class SlideshowTimingTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)

    def test_step_settings_and_portable_project_preserve_individual_modes(self):
        files = [self.root / name for name in ("a.png", "b.png")]
        for file in files:
            Image.new("RGB", (16, 12), "red").save(file)
        values = {"files": "|".join(map(str, files)), "interval": ".5", "transition-timing": "step",
                  "transition-step": "3", "transition-delay": "30", "transition-exact": "0",
                  "slide-settings": json.dumps([{"file": str(files[1]), "transition-timing": "duration",
                                                 "transition-duration": ".2"}])}
        self.assertEqual(settings(Job("slideshow", values, self.root)), (.5, "fade", 1.02))
        project = self.root / "project.json"
        save_project(project, values)
        loaded = load_project(project)
        self.assertEqual(loaded["transition-exact"], "0")
        items = slides(Job("slideshow", loaded, self.root))
        self.assertEqual([(item["timing"]["mode"], item["duration"]) for item in items],
                         [("step", 1.02), ("duration", .2)])
        data = json.loads(project.read_text())
        self.assertEqual(data["version"], 6)
        data["version"] = 5
        data["settings"] = {"interval": "4"}
        data["slides"] = []
        project.write_text(json.dumps(data))
        self.assertEqual(load_project(project)["transition-timing"], "duration")

    def test_step_bounds_do_not_accept_fractional_or_nonfinite_numbers(self):
        for key, values in (("transition-step", ("0", "26", "3.5", "nan", "inf")),
                            ("transition-delay", ("0", "4", "5001", "30.5", "nan")),
                            ("transition-exact", ("true", "2")),
                            ("transition-timing", ("other",))):
            for value in values:
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    timing_settings(Job("slideshow", {"transition-timing": "step", key: value}, self.root))
        for step, delay in ((1, 5), (25, 5000)):
            job = Job("slideshow", {"transition-timing": "step", "transition-step": str(step),
                                   "transition-delay": str(delay)}, self.root)
            self.assertEqual((timing_settings(job)["step"], timing_settings(job)["delay"]), (step, delay))

    def test_clock_pause_preserves_callback_phase_and_excludes_wall_time(self):
        now = [1000]
        timing = dict(mode="step", step=3, delay=30, exact=True)
        clock = TransitionClock(timing, 1.02, lambda: now[0])
        now[0] = 1015
        clock.pause()
        now[0] = 11015
        self.assertEqual(clock.progress, 0)
        clock.resume()
        self.assertEqual(clock.delay, 15)
        now[0] = 11030
        self.assertEqual(clock.tick(), .03)
        self.assertEqual(clock.delay, 30)
        now[0] = 11120
        self.assertEqual(clock.tick(), .12)
        # Each callback rounds independently; 5ms gives 1%, without carry.
        now[0] += 5
        self.assertEqual(clock.tick(), .13)
        now[0] += 5
        self.assertEqual(clock.tick(), .14)
        fixed = TransitionClock(dict(timing, exact=False), 1.02, lambda: now[0])
        now[0] += 9000
        self.assertEqual(fixed.tick(), .03)
        duration = TransitionClock(dict(timing, mode="duration"), .2, lambda: now[0])
        now[0] += 50
        duration.pause()
        now[0] += 10000
        self.assertEqual(duration.progress, .25)
        duration.resume()
        now[0] += 150
        self.assertEqual(duration.progress, 1)

    def test_three_languages_match_independently_recorded_original_callbacks(self):
        data = json.loads((ROOT / "tests/fixtures/slideshow_original_timing.json").read_text())
        samples = data["samples"]
        queries, expected = [], []
        for row in samples:
            query = [row[key] for key in ("progress", "step", "delay", "elapsed", "exact", "reverse")]
            queries.append(query)
            expected.append(row["result"])
            self.assertEqual(advance(*query), row["result"], row)
        if shutil.which("node"):
            script = (player_geometry("js") + "\nconsole.log(JSON.stringify(" + json.dumps(queries) +
                      ".map(q=>transitionAdvance(...q))));")
            # Generated geometry exceeds the Windows command-line limit.
            output = subprocess.check_output(["node", "-"], input=script, encoding="utf-8")
            self.assertEqual(json.loads(output), expected)
        if shutil.which("c++"):
            (self.root / "slideshow_rules.h").write_text(player_geometry("cpp"))
            source = self.root / "timing.cpp"
            source.write_text("""
#include "slideshow_rules.h"
#include <iostream>
int main(){double p,s,d,e;bool exact,reverse;
while(std::cin>>p>>s>>d>>e>>exact>>reverse)
std::cout<<transitionAdvance(p,s,d,e,exact,reverse)<<'\\n';}
""")
            executable = self.root / "timing"
            compiled = compile_harness(source)
            self.assertEqual(compiled.returncode, 0, compiled.stdout+compiled.stderr)
            inputs = "\n".join(" ".join(str(int(value)) for value in query) for query in queries)
            actual = subprocess.check_output([str(executable)], input=inputs, text=True)
            self.assertEqual(list(map(int, actual.split())), expected)

    @unittest.skipUnless(find_tool(["ffmpeg"]), "FFmpeg unavailable")
    def test_actual_video_samples_steps_then_full_hold_and_legacy_mode(self):
        from officertools.engine.slideshow_video import export
        files = [self.root / name for name in ("before.png", "after.png")]
        for file, color in zip(files, ("red", "blue")):
            Image.new("RGB", (32, 24), color).save(file)
        values = {"files": "|".join(map(str, files)), "interval": ".5", "transition": "fade",
                  "transition-timing": "step", "transition-step": "25", "transition-delay": "100",
                  "transition-exact": "1", "width": "32", "height": "24", "fps": "20"}
        for exact in ("0", "1"):
            result = export(Job("slideshow", dict(values, **{"transition-exact": exact}), self.root))
            raw = self.root / "decoded.rgb"
            run_cmd([find_tool(["ffmpeg"]), "-hide_banner", "-y", "-i", str(result.files[0]),
                     "-f", "rawvideo", "-pix_fmt", "rgb24", str(raw)])
            data, size = raw.read_bytes(), 32*24*3
            self.assertEqual(len(data)//size, 28)  # 10 hold + 8 transition + 10 hold
            for frame, expected in ((10, (255, 0, 0)), (12, (191, 0, 63)),
                                    (14, (127, 0, 127)), (16, (63, 0, 191)),
                                    (18, (0, 0, 255)), (27, (0, 0, 255))):
                pixel = data[frame*size:frame*size+3]
                self.assertTrue(all(abs(a-b) <= 5 for a, b in zip(pixel, expected)), (frame, pixel))
            self.assertIn("理想回调", result.message)
