"""Play the exported HTML under controlled media errors and delayed callbacks."""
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


CASES = {
    "missing_first": """
let reject;
media.play=function(){commands.push('play '+this.src);return new Promise((_,fail)=>{reject=fail;});};
await toggle();
const late=reject;
audio.onerror();
assert.equal(commands.at(-1),'play music-0001.wav');
late(new Error('failed request for the first track'));
await Promise.resolve();
assert.match(status.textContent,/music-0000.wav/);
assert.equal(playing,true);
""",
    "paused": """
await toggle();
await toggle();
const count=commands.length;
audio.onerror();
assert.equal(commands.length,count);
assert.equal(timer,null);
assert.equal(audio.src,'music-0000.wav','Pause must not open a new file');
audio.onended(); // stale event from the failed source
await toggle();
assert.equal(commands.at(-1),'play music-0001.wav');
listeners.pagehide();
audio.onerror();
assert.equal(commands.at(-1),'pause');
assert.equal(audio.src,'music-0001.wav','pagehide must not open a new file');
assert.equal(timer,null);
""",
    "middle": """
await toggle();
audio.onended();
audio.onerror();
assert.equal(commands.at(-1),'play music-0002.wav');
audio.onended();
if(config.musicLoop){
  assert.equal(commands.at(-1),'play music-0000.wav');
  audio.onended();
  assert.equal(commands.at(-1),'play music-0002.wav');
}else{
  assert.equal(musicFinished,true);
  assert.equal(commands.length,3);
}
assert.equal(playing,true);
""",
    "none_playable": """
await toggle();
audio.onerror();audio.onerror();audio.onerror();audio.onerror();
assert.equal(commands.length,3);
assert.equal(musicFinished,true);
assert.equal(playing,true);
assert.ok(timer!==null);
callbacks.get(timer)[0]();
assert.equal(ended,true);
await toggle();
assert.equal(commands.at(-1),'play music-0000.wav');
audio.onended();
assert.equal(commands.at(-1),'play music-0001.wav');
""",
    "permission_denied": """
media.play=function(){commands.push(this.src);return Promise.reject({name:'NotAllowedError'});};
await toggle();await Promise.resolve();
assert.deepEqual(commands,['music-0000.wav']);
assert.equal(musicIndex,0);
assert.equal(musicFinished,false);
""",
}


@unittest.skipUnless(shutil.which("node"), "Node unavailable")
class HtmlMusicErrorTests(unittest.TestCase):
    def test_playlist_recovers_without_background_play_or_unbounded_retries(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            img = root / "image.png"
            Image.new("RGB", (8, 8), "black").save(img)
            track = root / "silent.wav"
            with wave.open(str(track), "wb") as audio:
                audio.setparams((1, 2, 8000, 0, "NONE", ""))
                audio.writeframes(bytes(1600))
            for loop in ("0", "1"):
                opts = {"files": str(img), "music": "|".join([str(track)] * 3),
                        "transition": "cut", "loop": "0", "music-loop": loop}
                page = export(Job("slideshow", opts, root / loop)).files[0]
                script = page.read_text("utf-8").split("<script>")[1].split("</script>")[0]
                for name, case in CASES.items():
                    with self.subTest(name=name, loop=loop):
                        check = ("async function verify(){await Promise.resolve();\n" + case +
                                 "}\nverify().then(()=>console.log('PASS'),"
                                 "error=>{console.error(error);process.exitCode=1;});")
                        probe = root / (name + ".js")
                        probe.write_text(HARNESS + script + check, encoding="utf-8")
                        run = subprocess.run(["node", str(probe)], capture_output=True,
                                             encoding="utf-8", timeout=15)
                        self.assertEqual(run.returncode, 0, run.stderr)
                        self.assertEqual(run.stdout.strip(), "PASS")
