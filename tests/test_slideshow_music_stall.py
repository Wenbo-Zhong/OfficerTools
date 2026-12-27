"""Control a real exported playlist's media clock independently of its slide timer."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import wave

from PIL import Image

from officertools.engine.common import Job
from officertools.engine.slideshow_html import export
from test_slideshow_html_playback import HARNESS


def playlist(root):
    image = root / "image.png"
    Image.new("RGB", (8, 8), "black").save(image)
    tracks = []
    for i in (1, 2):
        track = root / f"silent-{i}.wav"
        with wave.open(str(track), "wb") as audio:
            audio.setparams((1, 2, 8000, 0, "NONE", ""))
            audio.writeframes(bytes(32000 * i))
        tracks.append(str(track))
    options = {"files": str(image), "music": "|".join(tracks), "loop": "0",
               "music-loop": "1", "interval": "90", "transition": "cut"}
    return export(Job("slideshow", options, root)).files[0]


CLOCK = r"""
function tasks(){return [...callbacks].filter(([id])=>id!==timer);}
function watchdog(){
  assert.equal(tasks().length,1,'exactly one music timer apart from the slide clock');
  const [id,[run,left]]=tasks()[0];return {id,run,left};
}
function fire(at){
  const call=watchdog();callbacks.delete(call.id);now=at;call.run();
}
async function verify(){
await Promise.resolve();
"""

CASES = {
    "pause_and_exit": """
await toggle();
const stale=watchdog();
assert.equal(stale.left,15000);
now=4000;await toggle();
assert.equal(tasks().length,0);
now=24000;stale.run();
assert.equal(musicIndex,0);
await toggle();stale.run();
assert.equal(watchdog().left,11000);
fire(35000);
assert.equal(musicIndex,1);
assert.equal(commands.at(-1),'play music-0001.wav');
assert.equal(callbacks.get(timer)[1],86000,'music timeout must not reset the slide clock');
const second=watchdog();listeners.pagehide();
now=90000;second.run();
assert.equal(commands.at(-1),'pause');
assert.equal(callbacks.size,0);
""",
    "real_progress_only": """
await toggle();
let end=0;
audio.buffered={length:1,end:()=>end};
now=4000;end=5;audio.onprogress();
now=7000;audio.onprogress();
fire(15000);assert.equal(watchdog().left,4000);
now=18000;audio.readyState=2;audio.onloadeddata();
fire(19000);assert.equal(watchdog().left,14000);
now=32000;audio.currentTime=7;audio.ontimeupdate();
fire(33000);assert.equal(watchdog().left,14000);
now=43000;audio.ontimeupdate();
fire(47000);assert.equal(musicIndex,1,'repeated events without progress must not keep a track alive');
""",
    "missed_timeupdate_and_old_track": """
await toggle();
audio.currentTime=15;
fire(15050);assert.equal(musicIndex,0);
const old=watchdog();audio.onended();
assert.equal(musicIndex,1);
now=31000;old.run();
assert.equal(musicIndex,1,'a timer belonging to the previous track cannot skip the next one');
assert.equal(playing,true);
""",
    "exhausted_then_replay": """
await toggle();fire(15000);fire(30000);
assert.equal(musicFinished,true);assert.equal(playing,true);
assert.equal(commands.at(-1),'pause','late data must not resume a timed-out final track');
assert.equal(tasks().length,0);
const finish=callbacks.get(timer)[0];callbacks.delete(timer);
finish();assert.equal(ended,true);
await toggle();
assert.equal(commands.at(-1),'play music-0000.wav');
assert.equal(watchdog().left,15000);
""",
    "permission_denied": """
media.play=()=>Promise.reject({name:'NotAllowedError'});
await toggle();await Promise.resolve();
assert.equal(tasks().length,0,'permission refusal must not start a timeout cascade');
assert.equal(musicFinished,false);
assert.equal(musicIndex,0);
""",
}


@unittest.skipUnless(shutil.which("node"), "Node unavailable")
class HtmlMusicStallTests(unittest.TestCase):
    def test_active_time_progress_and_track_changes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            script = playlist(root).read_text("utf-8").split("<script>")[1].split("</script>")[0]
            for name, case in CASES.items():
                with self.subTest(name=name):
                    probe = root / f"{name}.js"
                    probe.write_text(HARNESS + script + CLOCK + case + "}\nverify().then("
                                     "()=>console.log('PASS'),error=>{console.error(error);process.exitCode=1;});",
                                     encoding="utf-8")
                    run = subprocess.run(["node", str(probe)], capture_output=True,
                                         encoding="utf-8", timeout=15)
                    self.assertEqual(run.returncode, 0, run.stderr)
                    self.assertEqual(run.stdout.strip(), "PASS")
