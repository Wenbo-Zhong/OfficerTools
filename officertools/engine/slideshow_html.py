"""Offline slideshow with individual timing, transitions and an ordered music queue."""
import json
import shutil
from base64 import b64encode
from html import escape

from .common import Result
from .slideshow_effects import slides, music_files
from .slideshow_rules import player_geometry
from .slideshow_layout import settings as layout_settings, open_image
from .slideshow_edits import prepared_image


def export(job):
    items = slides(job)
    layout = layout_settings(job)
    folder = job.outdir / "slides"
    folder.mkdir(parents=True, exist_ok=True)
    config = []
    for index, item in enumerate(items):
        job.checkpoint()
        name = "{:06d}.png".format(index)
        with prepared_image(item, job.checkpoint) as image:
            image.save(folder / name, optimize=bool(item["compression"]))
        # Local file URLs otherwise taint Canvas in Chrome, preventing pixel
        # transitions from reading either the incoming or previous slide.
        image_data = "data:image/png;base64," + b64encode((folder / name).read_bytes()).decode("ascii")
        config.append(dict(file=name, image=image_data, interval=round(item["interval"] * 1000),
                           effect=item["effect"], duration=round(item["duration"] * 1000),
                           timing=item["timing"]))
    music = []
    for index, source in enumerate(music_files(job)):
        name = "music-{:04d}{}".format(index, source.suffix.lower())
        shutil.copy2(source, folder / name)
        music.append(name)
    if layout["background-image"]:
        with open_image(layout["background-image"]) as image:
            image.save(folder / "background.png")
        layout["background-data"] = "data:image/png;base64," + b64encode(
            (folder / "background.png").read_bytes()).decode("ascii")
        layout["background-image"] = "background.png"
    options = dict(slides=config, music=music, layout=layout, loop=job.flag("loop", True),
                   musicLoop=job.flag("music-loop", True))
    # JSON is script data, and must not be able to terminate its HTML element.
    data = json.dumps(options, ensure_ascii=True).replace("<", "\\u003c")
    html = folder / "index.html"
    html.write_text(TEMPLATE.replace("__TITLE__", escape(job.opt("title", "幻灯片")))
                    .replace("__CONFIG__", data).replace("__GEOMETRY__", player_geometry("js")),
                    encoding="utf-8")
    return Result("幻灯片已生成，支持逐张转场、播放/暂停、循环开关、全屏和音乐队列。", [html])


TEMPLATE = """<!DOCTYPE html><html lang="zh-CN"><meta charset="utf-8"><title>__TITLE__</title>
<style>html,body{margin:0;background:#000;color:#eee;height:100%;overflow:hidden}
canvas{position:absolute;inset:0;width:100vw;height:100vh}#old{visibility:hidden}
nav{position:fixed;z-index:3;bottom:12px;display:flex;gap:8px;align-items:center}
button{padding:9px 16px;cursor:pointer}body{display:flex;align-items:center;justify-content:center;font-family:sans-serif}
#status{max-width:30vw;font-size:13px}</style><body>
<canvas id="old" aria-hidden="true"></canvas><canvas id="p" role="img" aria-label="幻灯片"></canvas><audio id="music"></audio>
<nav><button onclick="step(-1)">上一张</button><button onclick="toggle()" id="play">播放</button>
<button onclick="step(1)">下一张</button><button onclick="toggleFullscreen()" id="fullscreen" aria-pressed="false">全屏</button>
<span id="position"></span><span id="status" role="status"></span></nav><script>
const config=__CONFIG__, slides=config.slides;
__GEOMETRY__
let i=0, timer=null, playing=false, ended=false, animations=[], pending=0, pendingAuto=null, pendingIndex=null;
let remaining=slides[0].interval, deadline=0, musicIndex=0, musicFinished=false;
const failedMusic=new Set();
let musicAttempt=0, pendingTrack=false;
const musicStallMs=15000;
let musicWatch=null;
const img=document.getElementById('p'), old=document.getElementById('old'), audio=document.getElementById('music');
const status=document.getElementById('status');
const fullscreen=document.getElementById('fullscreen');
async function toggleFullscreen(){
try{
if(document.fullscreenElement)await document.exitFullscreen();
else await document.documentElement.requestFullscreen();
if(status.textContent.startsWith('全屏操作失败：'))status.textContent='';
}catch(error){status.textContent='全屏操作失败：浏览器未允许切换，请使用浏览器菜单的全屏功能。';}}
document.addEventListener('fullscreenchange',()=>{
const active=!!document.fullscreenElement;
fullscreen.textContent=active?'退出全屏':'全屏';fullscreen.setAttribute('aria-pressed',String(active));});
let currentImage=null, previousImage=null, backgroundImage=null;
const incoming=document.createElement('canvas');
let activeTransition=null, fadeBuffers=null, randomPlan=null, unevenPlan=null, stretchBuffers=null, regionBuffers=null, pixelateBuffers=null;
const layout=config.layout;
function render(canvas,photo){
fadeBuffers=null;
randomPlan=null;
unevenPlan=null;
stretchBuffers=null;
regionBuffers=null;
pixelateBuffers=null;
const width=canvas.width=innerWidth,height=canvas.height=innerHeight,ctx=canvas.getContext('2d');
ctx.imageSmoothingQuality='high';
ctx.fillStyle=layout['background-color'];ctx.fillRect(0,0,width,height);
if(backgroundImage){
const bg=backgroundImage,mode=layout['background-mode'];
if(mode==='tile'){ctx.fillStyle=ctx.createPattern(bg,'repeat');ctx.fillRect(0,0,width,height);}
else{let w=bg.naturalWidth,h=bg.naturalHeight;
if(mode==='stretch'){w=width;h=height;}
else if(mode==='contain'||mode==='cover'){const s=(mode==='contain'?Math.min:Math.max)(width/w,height/h);w=Math.max(1,Math.floor(w*s+.5));h=Math.max(1,Math.floor(h*s+.5));}
ctx.drawImage(bg,Math.floor((width-w)/2),Math.floor((height-h)/2),w,h);}}
if(!photo)return;
let w=photo.naturalWidth,h=photo.naturalHeight;
const b=Math.min(layout['border-width'],Math.max(0,Math.floor((Math.min(width,height)-1)/2)));
if(layout['image-scale']){const aw=Math.max(1,width-2*b),ah=Math.max(1,height-2*b);
if(layout['image-aspect']){const s=Math.min(aw/w,ah/h);w=Math.max(1,Math.floor(w*s+.5));h=Math.max(1,Math.floor(h*s+.5));}
else{w=aw;h=ah;}}
const x=layout['image-center']?Math.floor((width-w-2*b)/2):0,y=layout['image-center']?Math.floor((height-h-2*b)/2):0;
ctx.fillStyle=layout['border-color'];
if(b){ctx.fillRect(x,y,w+2*b,b);ctx.fillRect(x,y+h+b,w+2*b,b);ctx.fillRect(x,y+b,b,h);ctx.fillRect(x+w+b,y+b,b,h);}
ctx.drawImage(photo,x+b,y+b,w,h);
}
function redraw(){render(old,previousImage);render(incoming,currentImage);
img.width=innerWidth;img.height=innerHeight;
if(activeTransition)paintTransition(activeTransition.effect,activeTransition.progress());
else paintTransition('cut',1);}
window.addEventListener('resize',redraw);
async function initialize(){
try{
const first=new Image();first.src=slides[0].image||slides[0].file;await first.decode();
if(!currentImage){currentImage=first;previousImage=first;redraw();}
if(layout['background-image']){const bg=new Image();bg.src=layout['background-data']||layout['background-image'];await bg.decode();backgroundImage=bg;redraw();}
}catch(e){status.textContent='图片或背景加载失败，请保持素材与 HTML 在同一文件夹内。';setPlaying(false);}}
initialize();
if(config.music.length)audio.src=config.music[0];
function update(){document.getElementById('play').textContent=playing?'暂停':ended?'重新播放':'播放';
document.getElementById('position').textContent=`${i+1} / ${slides.length}`;}
function schedule(){clearTimeout(timer);timer=null;
if(playing&&pendingIndex===null&&!(activeTransition&&activeTransition.stepped&&!activeTransition.complete)){
deadline=performance.now()+remaining;
const scheduled=setTimeout(()=>{if(timer!==scheduled||!playing)return;timer=null;step(1,true);},remaining);
timer=scheduled;}}
function paintTransition(effect,p){
const ctx=img.getContext('2d'),w=img.width,h=img.height;
ctx.clearRect(0,0,w,h);
const id=transitionIDs[effect],uneven=transitionUnevenAxes(id).some(Boolean);
const percent=transitionQuantizedProgress(p);
if(uneven){
if(!unevenPlan||unevenPlan.id!==id||unevenPlan.w!==w||unevenPlan.h!==h){
const after=incoming.getContext('2d').getImageData(0,0,w,h);
unevenPlan=transitionPrepareUneven(id,w,h,transitionRandomSeed(after.data,w,h));}
if(activeTransition&&activeTransition.stepped)transitionUpdateUneven(unevenPlan,p);
else transitionUpdateUnevenDuration(unevenPlan,p);}
if(effect==='cut'||percent>=100){randomPlan=null;pixelateBuffers=null;ctx.drawImage(incoming,0,0);return;}
if(transitionHasPixelate(id)){
try{
if(!pixelateBuffers||pixelateBuffers.plan.w!==w||pixelateBuffers.plan.h!==h){
const before=old.getContext('2d').getImageData(0,0,w,h),after=incoming.getContext('2d').getImageData(0,0,w,h);
pixelateBuffers={plan:transitionPreparePixelate(w,h,before.data),after:after.data,output:ctx.createImageData(w,h)};}
const {plan,after,output}=pixelateBuffers;
transitionUpdatePixelate(plan,after,p,!(activeTransition&&activeTransition.stepped));
output.data.set(plan.current);ctx.putImageData(output,0,0);
}catch(error){
status.textContent=error.message;animations.forEach(a=>a.cancel());playing=false;
clearTimeout(timer);timer=null;pauseMusic();pixelateBuffers=null;update();}
return;}
if(percent<=0){ctx.drawImage(old,0,0);return;}
if(transitionHasRegion(id)){
if(!regionBuffers||regionBuffers.width!==w||regionBuffers.height!==h){
const before=old.getContext('2d').getImageData(0,0,w,h),after=incoming.getContext('2d').getImageData(0,0,w,h);
regionBuffers={width:w,height:h,before:before.data,after:after.data,output:ctx.createImageData(w,h)};}
const {before,after,output}=regionBuffers;output.data.set(before);
transitionRegionPaint(id,w,h,p,output.data,after);
ctx.putImageData(output,0,0);return;}
if(transitionHasStretch(id)){
if(!stretchBuffers||stretchBuffers.width!==w||stretchBuffers.height!==h){
const before=old.getContext('2d').getImageData(0,0,w,h),after=incoming.getContext('2d').getImageData(0,0,w,h);
stretchBuffers={width:w,height:h,before:before.data,after:after.data,output:ctx.createImageData(w,h)};}
const {before,after,output}=stretchBuffers;output.data.set(before);
transitionStretchPaint(id,w,h,p,output.data,before,after);
ctx.putImageData(output,0,0);return;}
if(uneven){
ctx.drawImage(old,0,0);
for(const [left,top,right,bottom] of unevenPlan.copies){
if(left>=right||top>=bottom)continue;
ctx.save();ctx.beginPath();ctx.rect(left,top,right-left,bottom-top);
ctx.clip();ctx.drawImage(incoming,0,0);ctx.restore();}
return;}
if(effect==='fade'){
if(!fadeBuffers||fadeBuffers.width!==w||fadeBuffers.height!==h){
const before=old.getContext('2d').getImageData(0,0,w,h),after=incoming.getContext('2d').getImageData(0,0,w,h);
const output=ctx.createImageData(w,h);output.data.set(before.data);
fadeBuffers={width:w,height:h,before:before.data,after:after.data,output};}
const {before,after,output}=fadeBuffers;
const weight=transitionFadeWeight(p);
for(let i=0;i<before.length;i+=4)for(let c=0;c<3;c++)
output.data[i+c]=transitionFadeChannel(before[i+c],after[i+c],weight);
ctx.putImageData(output,0,0);return;}
const randomMode=transitionRandomMode(transitionIDs[effect]);
if(randomMode){
if(!fadeBuffers||fadeBuffers.width!==w||fadeBuffers.height!==h){
const before=old.getContext('2d').getImageData(0,0,w,h),after=incoming.getContext('2d').getImageData(0,0,w,h);
const output=ctx.createImageData(w,h);output.data.set(before.data);
fadeBuffers={width:w,height:h,before:before.data,after:after.data,output};}
const {before,after,output}=fadeBuffers;
if(!randomPlan||randomPlan.mode!==randomMode||randomPlan.w!==w||randomPlan.h!==h)
randomPlan=transitionPrepareRandom(randomMode,w,h,transitionRandomSeed(after,w,h));
transitionRandomPaint(randomPlan,before,w*4,after,w*4,output.data,w*4,p);
ctx.putImageData(output,0,0);return;}
const [bx,by,ax,ay,left,top,right,bottom,,,closing,multiple]=transitionGeometry(transitionIDs[effect],w,h,p);
ctx.drawImage(closing?incoming:old,bx,by);
const copies=transitionCopies(transitionIDs[effect],w,h,p);
if(multiple){
for(const [left,top,right,bottom,ax,ay] of copies){
if(left>=right||top>=bottom)continue;
ctx.save();ctx.beginPath();ctx.rect(left,top,right-left,bottom-top);
ctx.clip();ctx.drawImage(incoming,ax,ay);ctx.restore();}
return;}
ctx.save();ctx.beginPath();
ctx.rect(left,top,right-left,bottom-top);
ctx.clip();ctx.drawImage(closing?old:incoming,ax,ay);ctx.restore();
}
function animateTransition(effect,duration,timing={mode:'duration'}){
let elapsed=0,started=0,frame=null,running=false,cancelled=false,percent=0,pausedAt=null;
let last=Math.floor(performance.now()),nextDue=last+(timing.delay||16);
const stepped=timing.mode==='step';
function cancelFrame(){if(stepped)clearTimeout(frame);else cancelAnimationFrame(frame);frame=null;}
function requestTick(){frame=stepped?setTimeout(tick,Math.max(1,nextDue-Math.floor(performance.now()))):requestAnimationFrame(tick);}
const a={effect,stepped,complete:false,
progress:()=>stepped||transitionUnevenAxes(transitionIDs[effect]).some(Boolean)||transitionHasPixelate(transitionIDs[effect])?percent/100:
duration?Math.min(1,(running?performance.now()-started:elapsed)/duration):1,
play(){if(cancelled||running||a.complete)return;
if(pausedAt!==null){const gap=Math.floor(performance.now())-pausedAt;last+=gap;nextDue+=gap;pausedAt=null;}
running=true;started=performance.now()-elapsed;requestTick();},
pause(){if(!running)return;elapsed=Math.min(duration,performance.now()-started);
pausedAt=Math.floor(performance.now());running=false;cancelFrame();paintTransition(effect,a.progress());},
cancel(){cancelled=true;running=false;cancelFrame();},
finish(){elapsed=duration;percent=100;a.complete=true;running=false;cancelFrame();paintTransition(effect,1);}};
function tick(now){
if(cancelled||!running)return;
if(stepped){
const callbackTime=Math.floor(performance.now());
percent=transitionAdvance(percent,timing.step,timing.delay,(callbackTime-last)>>>0,timing.exact);
last=timing.exact?Math.floor(performance.now()):callbackTime;nextDue=last+timing.delay;
}else{elapsed=Math.min(duration,now-started);percent=Math.min(100,Math.floor(elapsed/duration*100+.5));}
paintTransition(effect,a.progress());
if(cancelled||!running)return;
if(a.progress()<1)requestTick();else{a.complete=true;running=false;
if(stepped){remaining=slides[i].interval;schedule();}}
}
activeTransition=a;animations.push(a);paintTransition(effect,0);if(playing)a.play();else a.finish();
}
function resetMusicWatch(){
if(musicWatch)clearTimeout(musicWatch.timer);
musicWatch=null;}
function musicProgress(){
const watch=musicWatch;
if(!watch||watch.timer===null)return;
// Repeated waiting/progress events alone are not evidence of useful data.
const ranges=audio.buffered;
const end=ranges&&ranges.length?ranges.end(ranges.length-1):0;
const position=audio.currentTime||0,ready=audio.readyState||0;
if(position>watch.position||ready>watch.ready||end>watch.buffered){
watch.position=Math.max(position,watch.position);
watch.ready=Math.max(ready,watch.ready);
watch.buffered=Math.max(end,watch.buffered);
watch.deadline=performance.now()+musicStallMs;
}}
audio.ontimeupdate=audio.onprogress=audio.onloadeddata=audio.onwaiting=musicProgress;
function pauseMusic(){
const watch=musicWatch;
if(watch&&watch.timer!==null){
musicProgress();
watch.left=Math.max(0,watch.deadline-performance.now());
clearTimeout(watch.timer);watch.timer=null;
}
audio.pause();}
function watchMusic(attempt){
if(!musicWatch)musicWatch={left:musicStallMs,position:0,ready:0,buffered:0,timer:null};
const watch=musicWatch;
watch.deadline=performance.now()+watch.left;
function check(){
if(!playing||attempt!==musicAttempt||watch!==musicWatch||watch.timer===null)return;
// Sample again in case the browser throttled timeupdate or progress.
musicProgress();
const left=watch.deadline-performance.now();
if(left>0){watch.timer=setTimeout(check,Math.ceil(left));return;}
if(audio.paused||audio.ended){resetMusicWatch();return;}
audio.pause();advanceMusic(true,true);
}
watch.timer=setTimeout(check,Math.ceil(watch.left));musicProgress();}
function playMusic(){
if(!config.music.length||musicFinished)return;
if(pendingTrack){pendingTrack=false;audio.src=config.music[musicIndex];}
const attempt=++musicAttempt;
watchMusic(attempt);
audio.play().catch(error=>{
// A late rejection from the old source must not overwrite the current status.
// A refused play request does not mean the underlying track is corrupt.
if(attempt===musicAttempt&&playing){
resetMusicWatch();
if(error.name!=='AbortError')status.textContent='音乐无法播放，请检查浏览器权限和支持的格式。';}});}
function advanceMusic(failed,timedOut=false){
if(pendingTrack||musicFinished||!config.music.length)return;
musicAttempt++;resetMusicWatch();
if(failed){
failedMusic.add(musicIndex);
status.textContent='已跳过无法加载的音乐：'+config.music[musicIndex]+(timedOut?'（连续 15 秒无进展）':'');
}
// Skip known failures on later loops. Exhaustion leaves the slides running
// silently, even when all files disappeared from the exported directory.
for(let n=0;n<config.music.length;n++){
if(musicIndex+1>=config.music.length){if(!config.musicLoop)break;musicIndex=0;}
else musicIndex++;
if(failedMusic.has(musicIndex))continue;
// A queued event may arrive after Pause or pagehide. Remember the next
// position without starting a new media request until playback resumes.
pendingTrack=true;if(playing)playMusic();return;
}
musicFinished=true;
if(failedMusic.size===config.music.length)status.textContent='没有可播放的音乐，幻灯片将继续播放。';
}
audio.onended=()=>advanceMusic(false);
audio.onerror=()=>advanceMusic(true);
function cancelPending(){pending++;pendingAuto=null;pendingIndex=null;}
async function step(n,automatic=false){
// Apply a burst of manual requests to the last requested page. The visible
// page remains the reference while an automatic decode is still in flight.
if(automatic&&(!playing||pendingIndex!==null))return;
const manualPending=pendingIndex!==null&&pendingAuto===null;
let next=(manualPending?pendingIndex:i)+n;
if(next<0||next>=slides.length){if(config.loop)next=(next+slides.length)%slides.length;
else{if(automatic&&next>=slides.length){ended=true;setPlaying(false);}return;}}
if(manualPending&&next===i){cancelPending();schedule();return;}
if(timer!==null){remaining=Math.max(0,deadline-performance.now());clearTimeout(timer);timer=null;}
const ticket=++pending, loaded=new Image();loaded.src=slides[next].image||slides[next].file;
pendingAuto=automatic?ticket:null;pendingIndex=next;
try{await loaded.decode();}catch(e){if(ticket===pending){pendingIndex=null;
status.textContent='图片加载失败：'+slides[next].file;setPlaying(false);}return;}
if(ticket!==pending)return;
pendingAuto=null;pendingIndex=null;
clearTimeout(timer);animations.forEach(a=>a.cancel());animations=[];
activeTransition=null;
previousImage=currentImage;currentImage=loaded;redraw();i=next;ended=false;remaining=slides[i].interval;
const effect=slides[i].effect, duration=slides[i].duration;
if(effect!=='cut'&&duration>0)animateTransition(effect,duration,slides[i].timing);
update();schedule();
}
function setPlaying(value){
playing=value;
if(playing){animations.forEach(a=>a.play());schedule();playMusic();}
else{if(timer!==null)remaining=Math.max(0,deadline-performance.now());
// A timer may have fired while the next image is still decoding. Do not
// advance under Pause. Manual page changes while paused are still allowed.
if(pendingAuto===pending){cancelPending();remaining=0;}
clearTimeout(timer);timer=null;animations.forEach(a=>a.pause());pauseMusic();}
update();}
window.addEventListener('pagehide',()=>{setPlaying(false);cancelPending();});
async function toggle(){
if(ended){cancelPending();const ticket=pending,first=new Image();first.src=slides[0].image||slides[0].file;
try{await first.decode();}catch(e){if(ticket===pending)status.textContent='首张图片加载失败。';return;}
if(ticket!==pending)return;i=0;animations.forEach(a=>a.cancel());animations=[];activeTransition=null;
currentImage=first;previousImage=first;redraw();
remaining=slides[0].interval;ended=false;musicIndex=0;musicFinished=false;pendingTrack=true;resetMusicWatch();
if(failedMusic.size){failedMusic.clear();
if(/^(已跳过无法加载的音乐|没有可播放的音乐)/.test(status.textContent))status.textContent='';}}
setPlaying(!playing);}
document.onkeydown=e=>{if(e.key==='ArrowRight')step(1);if(e.key==='ArrowLeft')step(-1);
if(e.code==='Space'){e.preventDefault();toggle();}};
update();
</script></body></html>"""
