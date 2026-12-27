"""Optional offline, real-time Chromium check. Pass the browser path and a scratch folder."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile

from test_slideshow_music_stall import playlist


# A local MediaSource with no appended data gives waiting without an error.
PROBE = """
<script>
const events=[],originTime=performance.now();
function record(label){
    events.push([Math.round(performance.now()-originTime),label,musicIndex,playing,audio.readyState]);
    document.body.dataset.events=JSON.stringify(events);
}
for(const label of ['error','play','playing','loadeddata','waiting','pause'])
    audio.addEventListener(label,()=>record(label));
const blocked=new MediaSource();
blocked.addEventListener('sourceopen',()=>record('sourceopen'));
audio.src=URL.createObjectURL(blocked);
toggle();
setTimeout(()=>{toggle();record('pause-click');},4000);
setTimeout(()=>record('paused-check'),22500);
setTimeout(()=>{toggle();record('resume-click');},24000);
setTimeout(()=>record('before-threshold'),34500);
setTimeout(()=>record('after-threshold'),36500);
</script>
"""

# Use a pair of child-process pipes, with no listening port or test server.
# Chromium virtual time can run ahead of the local WAV decoder.
DRIVER = r"""
const {spawn}=require('child_process');
const assert=require('assert').strict;
const [binary,url,profile]=process.argv.slice(2);
const browser=spawn(binary,['--headless','--mute-audio','--no-first-run','--no-default-browser-check',
    '--disable-background-networking','--autoplay-policy=no-user-gesture-required',
    '--remote-debugging-pipe','--user-data-dir='+profile],
    {stdio:['ignore','ignore','inherit','pipe','pipe'],windowsHide:true});
let seq=0,buffer='';
const requests=new Map();
browser.stdio[4].setEncoding('utf8');
browser.stdio[4].on('data',chunk=>{
    buffer+=chunk;
    for(let end;(end=buffer.indexOf('\x00'))>=0;){
        const msg=JSON.parse(buffer.slice(0,end));buffer=buffer.slice(end+1);
        if(!requests.has(msg.id))continue;
        const [ok,fail]=requests.get(msg.id);requests.delete(msg.id);
        if(msg.error)fail(Error(JSON.stringify(msg.error)));else ok(msg.result);
    }
});
function call(method,params={},sessionId){
    const id=++seq;
    return new Promise((ok,fail)=>{
        requests.set(id,[ok,fail]);
        browser.stdio[3].write(JSON.stringify({id,method,params,sessionId})+'\x00');
    });
}
const watchdog=setTimeout(()=>{browser.kill();process.exitCode=1;},55000);
async function main(){
    console.log(await call('Browser.getVersion'));
    const {targetId}=await call('Target.createTarget',{url:'about:blank'});
    const {sessionId}=await call('Target.attachToTarget',{targetId,flatten:true});
    await call('Page.navigate',{url},sessionId);
    let events=[];
    for(let n=0;n<44;n++){
        await new Promise(resolve=>setTimeout(resolve,1000));
        const result=await call('Runtime.evaluate',{
            expression:'document.body?.dataset.events || "[]"',returnByValue:true},sessionId);
        events=JSON.parse(result.result.value);
        if(events.some(e=>e[1]==='after-threshold')&&events.some(e=>e[1]==='playing'))break;
    }
    console.log(events);
    function observed(label,index,active){
        return events.some(e=>e[1]===label&&e[2]===index&&e[3]===active);
    }
    assert(!events.some(e=>e[1]==='error'));
    assert(observed('sourceopen',0,true)&&observed('waiting',0,true));
    assert(observed('paused-check',0,false)&&observed('before-threshold',0,true));
    assert(observed('after-threshold',1,true)&&observed('playing',1,true));
    console.log('PASS');
}
main().catch(error=>{console.error(error);process.exitCode=1;}).finally(async()=>{
    await call('Browser.close');clearTimeout(watchdog);
});
"""


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("chromium", type=Path)
    parser.add_argument("work", type=Path)
    parser.add_argument("--package", type=Path, help="Also require identical Windows launcher output")
    args = parser.parse_args()
    if args.package and args.work.resolve().is_relative_to(args.package.resolve()):
        parser.error("Keep test artifacts outside the package.")
    args.work.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="music-", dir=args.work)).resolve()
    print(root, flush=True)
    page = playlist(root)
    if args.package:
        launcher = (args.package / "tools/图片/图片幻灯片.exe").resolve(strict=True)
        out = root / "frozen"
        env = {k: v for k, v in os.environ.items() if k.upper() not in
               {"PYTHONPATH", "PYTHONHOME", "TCLLIBPATH", "TESSDATA_PREFIX", "OFFICERTOOLS_OCR_STAGE"}}
        env.update(PATH=str(Path(os.environ["SystemRoot"]) / "System32"), TEMP=str(root), TMP=str(root),
                   HOME=str(root), APPDATA=str(root/"profile-app"), LOCALAPPDATA=str(root/"local"))
        tracks = "|".join(str(root / f"silent-{i}.wav") for i in (1, 2))
        subprocess.run([str(launcher), "--run", f"files={root / 'image.png'}", f"music={tracks}",
                        "loop=0", "music-loop=1", "interval=90", "transition=cut", "format=html",
                        f"--out={out}"], check=True, env=env, timeout=60)
        frozen, = out.rglob("index.html")
        for item in page.parent.iterdir():
            if (frozen.parent / item.name).read_bytes() != item.read_bytes():
                raise AssertionError(f"Launcher differs from source export: {item.name}")
        page = frozen
        print("Launcher output matches source", flush=True)
    probe = page.with_name("probe.html")
    probe.write_text(page.read_text("utf-8").replace("</body>", PROBE + "</body>"), encoding="utf-8")
    driver = root / "driver.js"
    driver.write_text(DRIVER, encoding="utf-8")
    with (root / "browser.log").open("wb") as stderr:
        subprocess.run(["node", str(driver), str(args.chromium.resolve(strict=True)), probe.as_uri(),
                        str(root / "profile")], check=True, timeout=65, stderr=stderr)
