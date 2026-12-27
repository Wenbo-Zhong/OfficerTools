"""Race the exported HTML player against delayed and out-of-order decodes."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from PIL import Image

from officertools.engine.common import Job
from officertools.engine.slideshow_html import export
from test_slideshow_html_playback import HARNESS


CASES = {
    "manual_wins": """
const stale=callbacks.get(timer)[0];
const manual=step(-1);
stale();
assert.equal(queue.length,1,'old timer must not queue a page behind a manual choice');
queue[0].done();
await manual;
assert.equal(i,0);
assert.ok(timer!==null);
""",
    "rapid": """
const first=step(1),second=step(1);
queue[1].done();await second;
assert.equal(i,2,'two Next requests advance two slides during decode');
queue[0].fail(new Error('outdated'));await first;
assert.equal(i,2);
assert.equal(playing,true);
assert.ok(timer!==null);
""",
    "reverse": """
now=350;
const first=step(1);
await step(-1);
queue[0].done();await first;
assert.equal(i,0,'Previous must undo the pending Next');
assert.equal(callbacks.get(timer)[1],slides[0].interval-350);
""",
    "pause": """
const stale=callbacks.get(timer)[0];
await toggle();
stale();
assert.equal(queue.length,0,'a cancelled timer cannot advance after Pause');
const first=step(1),second=step(1);
queue[0].done();queue[1].done();await Promise.all([first,second]);
assert.equal(i,2);
assert.equal(timer,null);
await toggle();
assert.equal(callbacks.get(timer)[1],slides[2].interval);
""",
    "failed_manual": """
const first=step(1),second=step(1);
queue[1].fail(new Error('corrupt'));await second;
queue[0].done();await first;
assert.equal(i,0);
assert.equal(playing,false);
const retry=step(1);queue[2].done();await retry;
assert.equal(i,1);
assert.equal(timer,null);
""",
    "pagehide": """
const first=step(1);
listeners.pagehide();
queue[0].done();await first;
assert.equal(i,0);
assert.equal(playing,false);
assert.equal(timer,null);
await toggle();
assert.ok(timer!==null);
""",
}


@unittest.skipUnless(shutil.which("node"), "Node unavailable")
class HtmlNavigationTests(unittest.TestCase):
    def test_decoding_order_pause_reverse_and_close(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            files = []
            for color in ("red", "green", "blue"):
                path = root / f"{color}.png"
                Image.new("RGB", (12, 8), color).save(path)
                files.append(str(path))
            opts = {"files": "|".join(files), "transition": "cut", "loop": "0"}
            page = export(Job("slideshow", opts, root)).files[0]
            script = page.read_text("utf-8").split("<script>")[1].split("</script>")[0]
            for name, scenario in CASES.items():
                with self.subTest(name=name):
                    setup = """
async function verify(){
await Promise.resolve();await toggle();
const queue=[];
function defer(){
 Image.prototype.decode=()=>new Promise((done,fail)=>queue.push({done,fail}));
}
"""
                    if name == "manual_wins":
                        setup += "await step(1);\n"
                    suffix = """
}
verify().then(()=>console.log("DONE"),error=>{console.error(error);process.exitCode=1;});
"""
                    probe = root / (name + ".js")
                    probe.write_text(HARNESS + script + setup + "defer();\n" + scenario + suffix, "utf-8")
                    result = subprocess.run(["node", str(probe)], capture_output=True, text=True, timeout=15)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout.strip(), "DONE")
