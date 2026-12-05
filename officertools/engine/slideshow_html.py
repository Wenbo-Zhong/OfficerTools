"""Offline slideshow with individual timing, transitions and an ordered music queue."""
import json
import shutil
from html import escape

from .common import Result
from .slideshow_effects import slides, music_files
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
        prepared_image(item, job.checkpoint).save(folder / name, optimize=bool(item["compression"]))
        config.append(dict(file=name, interval=round(item["interval"] * 1000),
                           effect=item["effect"], duration=round(item["duration"] * 1000)))
    music = []
    for index, source in enumerate(music_files(job)):
        name = "music-{:04d}{}".format(index, source.suffix.lower())
        shutil.copy2(source, folder / name)
        music.append(name)
    if layout["background-image"]:
        open_image(layout["background-image"]).save(folder / "background.png")
        layout["background-image"] = "background.png"
    options = dict(slides=config, music=music, layout=layout, loop=job.flag("loop", True),
                   musicLoop=job.flag("music-loop", True))
    # JSON is script data, and must not be able to terminate its HTML element.
    data = json.dumps(options, ensure_ascii=True).replace("<", "\\u003c")
    html = folder / "index.html"
    html.write_text(TEMPLATE.replace("__TITLE__", escape(job.opt("title", "幻灯片")))
                    .replace("__CONFIG__", data), encoding="utf-8")
    return Result("幻灯片已生成，支持逐张转场、播放/暂停、循环开关、全屏和音乐队列。", [html])


TEMPLATE = """<!DOCTYPE html><html lang="zh-CN"><meta charset="utf-8"><title>__TITLE__</title>
<style>html,body{margin:0;background:#000;color:#eee;height:100%;overflow:hidden}
canvas{position:absolute;inset:0;width:100vw;height:100vh}
nav{position:fixed;z-index:3;bottom:12px;display:flex;gap:8px;align-items:center}
button{padding:9px 16px;cursor:pointer}body{display:flex;align-items:center;justify-content:center;font-family:sans-serif}
#status{max-width:30vw;font-size:13px}</style><body>
<canvas id="old" aria-hidden="true"></canvas><canvas id="p" role="img" aria-label="幻灯片"></canvas><audio id="music"></audio>
<nav><button onclick="step(-1)">上一张</button><button onclick="toggle()" id="play">播放</button>
<button onclick="step(1)">下一张</button><button onclick="document.documentElement.requestFullscreen()">全屏</button>
<span id="position"></span><span id="status" role="status"></span></nav><script>
const config=__CONFIG__, slides=config.slides;
let i=0, timer=null, playing=false, ended=false, animations=[], pending=0;
let remaining=slides[0].interval, deadline=0, musicIndex=0, musicFinished=false;
const img=document.getElementById('p'), old=document.getElementById('old'), audio=document.getElementById('music');
const status=document.getElementById('status');
let currentImage=null, previousImage=null, backgroundImage=null;
const layout=config.layout;
function render(canvas,photo){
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
function redraw(){render(old,previousImage);render(img,currentImage);}
window.addEventListener('resize',redraw);
async function initialize(){
try{
const first=new Image();first.src=slides[0].file;await first.decode();
if(!currentImage){currentImage=first;previousImage=first;redraw();}
if(layout['background-image']){const bg=new Image();bg.src=layout['background-image'];await bg.decode();backgroundImage=bg;redraw();}
}catch(e){status.textContent='图片或背景加载失败，请保持素材与 HTML 在同一文件夹内。';setPlaying(false);}}
initialize();
if(config.music.length)audio.src=config.music[0];
function update(){document.getElementById('play').textContent=playing?'暂停':ended?'重新播放':'播放';
document.getElementById('position').textContent=`${i+1} / ${slides.length}`;}
function schedule(){clearTimeout(timer);if(playing){deadline=performance.now()+remaining;timer=setTimeout(()=>step(1,true),remaining);}}
function animate(el,frames,duration){const a=el.animate(frames,{duration,fill:'both',easing:'linear'});animations.push(a);if(!playing)a.finish();}
function playMusic(){if(config.music.length&&!musicFinished)audio.play().catch(error=>{
if(playing&&error.name!=='AbortError')status.textContent='音乐无法播放，请检查浏览器支持的格式。';});}
audio.onended=()=>{musicIndex++;if(musicIndex>=config.music.length){if(config.musicLoop)musicIndex=0;else{musicFinished=true;return;}}
audio.src=config.music[musicIndex];if(playing)playMusic();};
audio.onerror=()=>{status.textContent='音乐加载失败：'+config.music[musicIndex];};
async function step(n,automatic=false){
let next=i+n;
if(next<0||next>=slides.length){if(config.loop)next=(next+slides.length)%slides.length;
else{if(automatic&&next>=slides.length){ended=true;setPlaying(false);}return;}}
const ticket=++pending, loaded=new Image();loaded.src=slides[next].file;
try{await loaded.decode();}catch(e){if(ticket===pending){status.textContent='图片加载失败：'+slides[next].file;setPlaying(false);}return;}
if(ticket!==pending)return;
clearTimeout(timer);animations.forEach(a=>a.cancel());animations=[];
previousImage=currentImage;currentImage=loaded;redraw();i=next;ended=false;remaining=slides[i].interval;
const effect=slides[i].effect, duration=slides[i].duration;
if(effect==='fade')animate(img,[{opacity:0},{opacity:1}],duration);
if(effect.startsWith('wipe-')){
const edges={'wipe-left':'0 0 0 100%','wipe-right':'0 100% 0 0','wipe-up':'100% 0 0 0','wipe-down':'0 0 100% 0'};
animate(img,[{clipPath:`inset(${edges[effect]})`},{clipPath:'inset(0 0 0 0)'}],duration);}
if(effect.startsWith('slide-')){
const vertical=effect.endsWith('up')||effect.endsWith('down'), axis=vertical?'Y':'X';
const sign=effect.endsWith('left')||effect.endsWith('up')?1:-1;
animate(img,[{transform:`translate${axis}(${sign*100}%)`},{transform:`translate${axis}(0)`}],duration);
animate(old,[{transform:`translate${axis}(0)`},{transform:`translate${axis}(${-sign*100}%)`}],duration);}
if(effect.startsWith('cover-')){
const offsets={'cover-left':[1,0],'cover-right':[-1,0],'cover-up':[0,1],'cover-down':[0,-1],
'cover-northwest':[1,1],'cover-southwest':[1,-1],'cover-southeast':[-1,-1],'cover-northeast':[-1,1]};
const [x,y]=offsets[effect];
animate(img,[{transform:`translate(${x*100}%,${y*100}%)`},{transform:'translate(0,0)'}],duration);}
if((effect.startsWith('reveal-')||effect.startsWith('close-'))&&
   (effect.endsWith('horizontal')||effect.endsWith('vertical'))){
const middle=effect.endsWith('horizontal')?'0 50% 0 50%':'50% 0 50% 0';
if(effect.startsWith('reveal-'))animate(img,[{clipPath:`inset(${middle})`},{clipPath:'inset(0)'}],duration);
else animate(old,[{clipPath:'inset(0)',zIndex:1},{clipPath:`inset(${middle})`,zIndex:1}],duration);}
if(effect.endsWith('-box')||effect.endsWith('-ellipse')||effect.endsWith('-diamond')){
const closing=effect.startsWith('close-');
let empty='inset(50% 50% 50% 50%)',full='inset(0 0 0 0)';
if(effect.endsWith('-ellipse')){empty='ellipse(0% 0% at 50% 50%)';full='ellipse(70.710678% 70.710678% at 50% 50%)';}
if(effect.endsWith('-diamond')){
empty='polygon(50% 50%,50% 50%,50% 50%,50% 50%)';
full='polygon(-50% 50%,50% -50%,150% 50%,50% 150%)';}
animate(closing?old:img,[{clipPath:closing?full:empty,zIndex:closing?1:0},
{clipPath:closing?empty:full,zIndex:closing?1:0}],duration);}
update();schedule();
}
function setPlaying(value){
playing=value;
if(playing){animations.forEach(a=>a.play());schedule();playMusic();}
else{remaining=Math.max(0,deadline-performance.now());clearTimeout(timer);timer=null;animations.forEach(a=>a.pause());audio.pause();}
update();}
async function toggle(){
if(ended){const ticket=++pending,first=new Image();first.src=slides[0].file;
try{await first.decode();}catch(e){status.textContent='首张图片加载失败。';return;}
if(ticket!==pending)return;i=0;currentImage=first;previousImage=first;redraw();animations.forEach(a=>a.cancel());animations=[];
remaining=slides[0].interval;ended=false;musicIndex=0;musicFinished=false;if(config.music.length)audio.src=config.music[0];}
setPlaying(!playing);}
document.onkeydown=e=>{if(e.key==='ArrowRight')step(1);if(e.key==='ArrowLeft')step(-1);
if(e.code==='Space'){e.preventDefault();toggle();}};
update();
</script></body></html>"""
