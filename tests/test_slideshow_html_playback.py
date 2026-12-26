"""Drive the exported script with deterministic image, clock and media events."""
import shutil
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path

from PIL import Image

from officertools.engine.common import Job
from officertools.engine.slideshow_html import export


HARNESS = r"""
const assert=require('assert').strict;
const listeners={}, callbacks=new Map(), commands=[];
let now=0, seq=0, deferred=null;
const performance={now:()=>now};
const setTimeout=(fn,ms)=>{callbacks.set(++seq,[fn,ms]);return seq;};
const clearTimeout=id=>callbacks.delete(id);
const window={addEventListener:(name,fn)=>{listeners[name]=fn;}};
const innerWidth=80,innerHeight=60;
const media={play(){commands.push('play '+this.src);return Promise.resolve();},
             pause(){commands.push('pause');}};
const node=()=>({getContext:()=>({fillRect(){},clearRect(){},drawImage(){}})});
const document={createElement:node,addEventListener(){},getElementById:id=>id==='music'?media:node()};
class Image {constructor(){this.naturalWidth=8;this.naturalHeight=8;}
             decode(){return deferred||Promise.resolve();}}
"""

SCENARIO = r"""
async function check(){
await Promise.resolve();
await toggle();
assert.deepEqual(commands,['play music-0000.wav']);
audio.onended();
assert.equal(commands.at(-1),'play music-0001.wav');
const finish=callbacks.get(timer)[0];
let release;
deferred=new Promise(resolve=>{release=resolve;});
finish();  // Automatic advance has started decoding but cannot display yet.
await toggle();
assert.equal(commands.at(-1),'pause');
const pausedCalls=commands.length;
audio.onended();
assert.equal(commands.length,pausedCalls);
release();
await Promise.resolve();
assert.equal(i,0,'a decoded image must not advance the paused presentation');
assert.equal(playing,false);
assert.equal(timer,null);
await toggle();
assert.equal(callbacks.get(timer)[1],0,'resume retries the deferred page immediately');
if(config.musicLoop){
  assert.equal(commands.at(-1),'play music-0000.wav');
}else{
  assert.equal(musicFinished,true);
  assert.equal(commands.length,pausedCalls);
}
callbacks.get(timer)[0]();
await Promise.resolve();
assert.equal(i,1);
assert.equal(playing,true);
listeners.pagehide();
assert.equal(playing,false);
assert.equal(commands.at(-1),'pause');
assert.equal(timer,null);
}
check().catch(error=>{console.error(error);process.exitCode=1;});
"""


@unittest.skipUnless(shutil.which("node"), "Node unavailable")
class HtmlPlaybackTests(unittest.TestCase):
    def test_music_and_delayed_automatic_page_change_respect_pause_and_exit(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            image = folder / "重复图片.png"
            Image.new("RGBA", (8, 8), (14, 83, 29, 128)).save(image)
            tracks = []
            for frames in (800, 1600):
                path = folder / f"{frames}.wav"
                with wave.open(str(path), "wb") as audio:
                    audio.setparams((1, 2, 8000, 0, "NONE", ""))
                    audio.writeframes(bytes(2 * frames))
                tracks.append(str(path))
            for loop in ("0", "1"):
                with self.subTest(loop=loop):
                    options = {"files": f"{image}|{image}", "music": "|".join(tracks),
                               "transition": "cut", "loop": "0", "music-loop": loop}
                    page = export(Job("slideshow", options, folder / loop)).files[0]
                    script = page.read_text("utf-8").split("<script>")[1].split("</script>")[0]
                    probe = folder / "playback.js"
                    probe.write_text(HARNESS + script + SCENARIO, encoding="utf-8")
                    run = subprocess.run(["node", str(probe)], capture_output=True, encoding="utf-8")
                    self.assertEqual(run.returncode, 0, run.stderr)
