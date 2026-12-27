"""Run the actual native playback functions with declared Win32 timer and MCI I/O.

Does not exercise Windows timers, GDI, audio devices or screen-saver integration.
"""
import shutil
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.slideshow_cpp import compile_harness

from officertools.engine.slideshow_rules import player_geometry

ROOT = Path(__file__).resolve().parents[1]

HARNESS = r"""
#include <cstdint>
#include <map>
#include <memory>
#include <string>
#include <vector>
#include <iostream>
#include <iomanip>
#include "slideshow_rules.h"
using UINT=uint32_t;using BYTE=unsigned char;using ULONGLONG=unsigned long long;using LONGLONG=long long;
using HWND=int;using LRESULT=int;
constexpr bool FALSE=false;constexpr int MB_ICONERROR=0;
struct Bitmap{};struct IStream{void Release(){};};
__TIMING__
static UINT current=0,intervalMs=0,effect=0,transitionMs=0,remainingMs=0;
static ULONGLONG transitionStarted=0,pauseStarted=0,transitionLast=0,transitionNextTick=0,nextSlide=0;
static int transitionPercent=0;
static TransitionRandomPlan randomPlan;
static TransitionUnevenPlan unevenPlan;
static TransitionPixelatePlan pixelatePlan;
static std::unique_ptr<Bitmap> pixelateIncoming;
static UINT unevenId=0,unevenSeed=0,unevenFirst=0,unevenSecond=0,unevenThird=0;
static bool preview=false,audioOpen=false,paused=false,musicFinished=false,
finished=false,loopSlides=false,loopMusic=false;
static std::wstring title=L"fixture";
static HWND buttons[5]={1,2,3,4,5};
static std::vector<Timing> timings;
static std::vector<std::pair<const BYTE*,UINT>> frames={{nullptr,1},{nullptr,2}};
static std::unique_ptr<Bitmap> bitmap,previousBitmap;
static IStream* imageStream=nullptr;
static IStream* previousStream=nullptr;
static ULONGLONG now=0;
static std::map<UINT,UINT> timers;
static int destroyed=0;
ULONGLONG GetTickCount64(){return now;}
UINT SetTimer(HWND,UINT id,UINT delay,void*){timers[id]=delay;return id;}
void KillTimer(HWND,UINT id){timers.erase(id);}
void DestroyWindow(HWND){++destroyed;}
static std::wstring toggleLabel;
void SetWindowTextW(HWND target,const wchar_t* text){if(target==buttons[1])toggleLabel=text;}
void InvalidateRect(HWND,void*,bool){}
void MessageBoxW(HWND,const wchar_t*,const wchar_t*,int){}
constexpr UINT MCI_NOTIFY_SUCCESSFUL=1;
std::vector<std::wstring> audioCommands;
UINT mciSendStringW(const wchar_t* command,void*,int,...){
audioCommands.emplace_back(command);return 0;}
bool decodeImage(std::pair<const BYTE*,UINT>,std::unique_ptr<Bitmap>& output,IStream*&){
output=std::make_unique<Bitmap>();return true;}
bool updateUnevenFrame(HWND,double progress){
if(unevenPlan.id!=int(effect))unevenPlan=transitionPrepareUneven(effect,
timings[current].mode?31:65,timings[current].mode?19:49,unevenSeed);
__UNEVEN_UPDATE__
return true;}
bool updatePixelateFrame(HWND,double progress){
if(!transitionHasPixelate(effect))return true;
const int w=timings[current].mode?31:65,h=timings[current].mode?19:49;
static std::vector<BYTE> after;
if(pixelatePlan.current.empty()){
std::vector<BYTE> before(w*h*3);after.resize(w*h*3);
for(int y=0;y<h;++y)for(int x=0;x<w;++x){int a=(y*w+x)*3;
before[a]=(x*17+y*11)%256;before[a+1]=(x*3+y*19)%256;before[a+2]=(x*13+y*7)%256;
after[a]=(x*7+y*23+41)%256;after[a+1]=(x*29+y*5+89)%256;after[a+2]=(x*11+y*31+173)%256;}
if(!transitionPreparePixelate(pixelatePlan,w,h,before.data(),w*3,3,3))return false;}
return transitionUpdatePixelate(pixelatePlan,after.data(),w*3,progress,!timings[current].mode);}
__FUNCTIONS__
LRESULT dispatchTimer(HWND hwnd,UINT wp){
__TIMER__
return 0;}
LRESULT dispatchMusic(HWND hwnd,UINT wp){
__MUSIC__
return 0;}
void check(bool condition,const char* label){if(!condition){std::cerr<<label<<'\n';std::exit(1);}}
void printPixels(){
std::cout<<"pixels:";
for(auto value:pixelatePlan.current)std::cout<<std::hex<<std::setw(2)<<std::setfill('0')<<int(value);
std::cout<<std::dec<<'\n';}
int main(int argc,char** argv){
if(argc!=2 && argc!=7)return 2;
std::string scenario=argv[1];
if(argc==7){unevenId=std::stoul(argv[2]);unevenSeed=std::stoul(argv[3]);
unevenFirst=std::stoul(argv[4]);unevenSecond=std::stoul(argv[5]);unevenThird=std::stoul(argv[6]);}
UINT mode=scenario=="duration" || scenario=="uneven-duration" || scenario=="pixelate-duration"?0:1;
UINT exact=scenario=="jitter-fixed"?0:1;
timings={{500,1,400,mode,25,100,exact},{500,1,400,mode,25,100,exact}};
if(scenario=="uneven" || scenario=="uneven-duration")timings[1].effect=unevenId;
if(scenario=="pixelate" || scenario=="pixelate-duration")timings[1].effect=172;
check(loadFrame(),"load first");schedule(1);
check(timers[1]==500 && !previousBitmap,"initial hold");
if(scenario=="retired"){
audioOpen=true;playAudio(1);
timings[1].mode=0;
now=400;step(1,1);check(current==1 && nextSlide==900,"manual page starts a new deadline");
now=500;dispatchTimer(1,1);
check(!paused && !finished && current==1 && timers[1]==400 && audioCommands.size()==1,
"ignore old timer without pausing music");
now=600;toggle(1);now=10600;toggle(1);
now=10601;dispatchTimer(1,1);
check(!paused && !finished && timers[1]==299 && nextSlide==10900 && audioCommands.size()==3,
"resume keeps deadline when an old timer arrives");
now=10800;dispatchTimer(1,2);now=10900;dispatchTimer(1,1);
check(finished && paused && timers.empty() && audioCommands.size()==4,"real deadline pauses music");
step(1,-1);
check(current==0 && paused && !finished && toggleLabel==L"播放","manual back clears finished label");
return 0;}
if(scenario=="music"){
const std::wstring start=L"play officebox_music from 0 notify";
const std::wstring hold=L"pause officebox_music",resume=L"resume officebox_music notify";
audioOpen=true;preview=true;playAudio(1);check(audioCommands.empty(),"silent preview");
preview=false;loopMusic=true;playAudio(1);
toggle(1);toggle(1);
check(audioCommands==std::vector<std::wstring>{start,hold,resume},"normal pause preserves position");
dispatchMusic(1,2);check(audioCommands.size()==3,"interrupted notification ignored");
dispatchMusic(1,1);check(audioCommands.size()==4 && audioCommands.back()==start,"queue loops from start");
toggle(1);dispatchMusic(1,1);
check(audioCommands.size()==5 && audioCommands.back()==hold,"late completion stays silent while paused");
toggle(1);check(audioCommands.size()==6 && audioCommands.back()==start,"resume starts next loop");
loopMusic=false;toggle(1);dispatchMusic(1,1);toggle(1);
check(musicFinished && audioCommands.size()==7,"completed queue stays silent when not looping");
toggle(1);finished=true;toggle(1);
check(!musicFinished && !paused && audioCommands.size()==8 && audioCommands.back()==start,"replay resets queue");
return 0;}
now=500;dispatchTimer(1,1);
check(current==1 && previousBitmap && timers[2]==(mode?100U:16U),"start incoming transition");
if(scenario=="pixelate" || scenario=="pixelate-duration"){
// Execute the real WM_TIMER branch without any WM_PAINT dispatch.
now=600;dispatchTimer(1,2);
check(pixelatePlan.percent==25 && transitionPercent==25,"first cumulative callback");printPixels();
now=700;dispatchTimer(1,2);
check(pixelatePlan.percent==50 && transitionPercent==50,"coalesced cumulative callback");printPixels();
auto retained=pixelatePlan.current;updatePixelateFrame(1,.5);
check(pixelatePlan.current==retained,"same progress paint leaves pixels unchanged");
now=750;toggle(1);now=10750;dispatchTimer(1,2);
check(pixelatePlan.current==retained,"paused timer leaves pixels unchanged");toggle(1);
now=10800;dispatchTimer(1,2);
check(pixelatePlan.percent==75 && transitionPercent==75,"resume excludes paused time");printPixels();
now=10900;dispatchTimer(1,2);
check(!previousBitmap && pixelatePlan.current.empty() && pixelatePlan.original.empty()
&& !pixelateIncoming && timers[1]==(mode?500U:250U),"completion releases cumulative frame");
}else if(scenario=="uneven" || scenario=="uneven-duration"){
// No WM_PAINT is dispatched between these progress callbacks.
now=600;dispatchTimer(1,2);
check(transitionPercent==25 && unevenPlan.percent==25 && unevenPlan.seed==unevenFirst,"first callback region");
now=700;dispatchTimer(1,2);
check(transitionPercent==50 && unevenPlan.percent==50 && unevenPlan.seed==unevenSecond,"coalesced callback seed");
auto seed=unevenPlan.seed;updateUnevenFrame(1,.5);
check(unevenPlan.seed==seed,"same progress WM_PAINT preserves seed");
now=750;toggle(1);now=10750;toggle(1);
check(unevenPlan.seed==seed,"pause and resume preserve seed");
now=10800;dispatchTimer(1,2);
check(transitionPercent==75 && unevenPlan.seed==unevenThird,"third callback seed");
now=10900;dispatchTimer(1,2);
check(!previousBitmap && unevenPlan.id==0 && timers[1]==(mode?500U:250U),"completion releases region");
if(!mode)check(nextSlide==11000,"duration retains total interval");
}else if(scenario=="duration"){
check(timers[1]==500,"duration schedules total interval");
now=600;toggle(1);check(paused && remainingMs==400 && timers.empty(),"duration pause");
now=10600;toggle(1);check(!paused && nextSlide==11000,"duration resume deadline");
now=10900;dispatchTimer(1,2);check(!previousBitmap && nextSlide==11000,"duration finishes before total deadline");
}else if(scenario=="jitter-exact" || scenario=="jitter-fixed"){
now=800;dispatchTimer(1,2);
check(transitionPercent==(exact?75:25),"actual delay versus fixed step");
check(!timers.count(1) && transitionNextTick==900,"jitter keeps hold suspended");
}else{
check(!timers.count(1),"step suspends hold");
now=501;dispatchTimer(1,1);check(current==1 && transitionPercent==0,"ignore retired hold timer");
now=550;dispatchTimer(1,2);check(transitionPercent==0,"ignore early queued transition callback");
now=600;dispatchTimer(1,2);check(transitionPercent==25,"first step");
now=650;toggle(1);
check(paused && remainingMs==500 && timers.empty(),"pause transition retains full hold");
now=10650;toggle(1);
check(!paused && timers[2]==50 && !timers.count(1),"resume remaining callback phase");
now=10700;dispatchTimer(1,2);check(transitionPercent==50,"resume excludes paused wall time");
now=10800;dispatchTimer(1,2);check(transitionPercent==75,"third step");
now=10900;dispatchTimer(1,2);
check(transitionPercent==100 && !previousBitmap && timers[1]==500 && nextSlide==11400,"finish then full hold");
now=11000;toggle(1);check(paused && remainingMs==400,"pause hold preserves remaining");
now=21000;toggle(1);check(nextSlide==21400,"resume remaining hold");
now=21400;dispatchTimer(1,1);check(finished && paused && timers.empty(),"no-loop ends");
toggle(1);check(current==0 && !finished && !paused && timers[1]==500,"replay starts first hold");
toggle(1);step(1,1);
check(current==1 && paused && !previousBitmap && timers.empty(),"manual page while paused completes immediately");
}
check(destroyed==0,"no decoding failure");
std::cout<<scenario<<" passed\n";
}
"""


@unittest.skipUnless(shutil.which("c++"), "C++ unavailable")
class NativeTimingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temporary.name)
        source = (ROOT / "packaging/windows/slideshow_player.cpp").read_text()
        timing = source[source.index("struct Timing {"):source.index("static std::vector<Timing>")]
        functions = source[source.index("static bool loadFrame()"):source.index("static void drawFrame(")]
        timer = source[source.index("    case WM_TIMER:")+len("    case WM_TIMER:"):
                       source.index("    case MM_MCINOTIFY:")]
        music = source[source.index("    case MM_MCINOTIFY:")+len("    case MM_MCINOTIFY:"):
                       source.index("    case WM_COMMAND:")]
        (cls.root / "slideshow_rules.h").write_text(player_geometry("cpp"))
        from officertools.engine.slideshow_rules import EFFECTS
        sequences = []
        for name in ("slideshow_original_uneven.json", "slideshow_original_speckle.json"):
            reference = json.loads((ROOT / "tests/fixtures" / name).read_text())
            sequences.extend(row for row in reference["sequences"] if row["size"] == [31, 19]
                             and row["percentages"][:5] == [0, 1, 1, 10, 25])
        cls.uneven_cases = [[EFFECTS.index(row["effect"]), row["initial_seed"],
                            *(row["frames"][index]["seed_after"] for index in (1, 3, 4))]
                           for row in sequences]
        duration_sequences = []
        for name in ("slideshow_original_uneven.json", "slideshow_original_speckle.json"):
            reference = json.loads((ROOT / "tests/fixtures" / name).read_text())
            duration_sequences.extend(row for row in reference["sequences"] if row["size"] == [65, 49]
                                      and row["percentages"] == list(range(101)))
        cls.duration_cases = [[EFFECTS.index(row["effect"]), row["initial_seed"],
                              *(row["frames"][percent]["seed_after"] for percent in (25, 50, 75))]
                             for row in duration_sequences]
        # Use the actual native mode dispatch, replacing only the GDI preparation.
        uneven_update = source[source.index("    if (timings[current].mode) transitionUpdateUneven("):
                               source.index("    return true;\n}", source.index("static bool updateUnevenFrame("))]
        (cls.root / "native.cpp").write_text(
            HARNESS.replace("__TIMING__", timing).replace("__FUNCTIONS__", functions)
            .replace("__TIMER__", timer).replace("__MUSIC__", music).replace("__UNEVEN_UPDATE__", uneven_update))
        compiled = compile_harness(cls.root / "native.cpp")
        if compiled.returncode:
            cls.temporary.cleanup()
            raise AssertionError(compiled.stdout+compiled.stderr)

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def run_scenario(self, scenario, arguments=()):
        result = subprocess.run([str(self.root / "native"), scenario, *map(str, arguments)],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout+result.stderr)

    def test_original_step_pause_hold_end_and_replay(self):
        self.run_scenario("step")

    def test_music_completion_racing_pause_and_replay(self):
        self.run_scenario("music")

    def test_retired_timer_does_not_skip_manual_or_resumed_page_or_cut_music(self):
        self.run_scenario("retired")

    def test_exact_callbacks_use_actual_elapsed_time(self):
        self.run_scenario("jitter-exact")

    def test_fixed_callbacks_advance_only_once_after_delay(self):
        self.run_scenario("jitter-fixed")

    def test_existing_duration_keeps_transition_inside_total_interval(self):
        self.run_scenario("duration")

    def test_uneven_progress_callbacks_advance_without_paint_and_pause_preserves_seed(self):
        self.assertEqual(len(self.uneven_cases), 22)
        for arguments in self.uneven_cases:
            with self.subTest(effect_id=arguments[0]):
                self.run_scenario("uneven", arguments)

    def test_duration_random_callbacks_without_paint_match_original_one_percent_sequence(self):
        self.assertEqual(len(self.duration_cases), 22)
        for arguments in self.duration_cases:
            with self.subTest(effect_id=arguments[0]):
                self.run_scenario("uneven-duration", arguments)

    def test_pixelate_callbacks_without_paint_pause_and_completion_match_original_pixels(self):
        import hashlib
        reference = json.loads((ROOT / "tests/fixtures/slideshow_original_pixelate_extended.json").read_text())
        for scenario, size, percentages in (("pixelate", [31, 19], [0, 25, 50, 75, 100]),
                                             ("pixelate-duration", [65, 49], list(range(101)))):
            sequence = next(row for row in reference["sequences"]
                            if row["size"] == size and row["percentages"] == percentages)
            expected = [row["sha256"] for row in sequence["frames"] if row["progress"] in (25, 50, 75)]
            result = subprocess.run([str(self.root / "native"), scenario], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            pixels = [bytes.fromhex(line[len("pixels:"):]) for line in result.stdout.splitlines()
                      if line.startswith("pixels:")]
            self.assertEqual([hashlib.sha256(frame).hexdigest() for frame in pixels], expected)
