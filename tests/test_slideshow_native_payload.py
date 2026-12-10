"""Compile the actual native loader with declared in-memory Win32 I/O.

This verifies payload versions and numeric bounds, without Windows/GDI,
image decoding or music playback. The loader body is not reimplemented.
"""
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

from officertools.engine.slideshow_rules import EFFECTS, PLAYER_FORMAT, player_geometry

ROOT = Path(__file__).resolve().parents[1]
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def payload(version, effect=0, individual_effect=None, timing=(0, 3, 30, 1)):
    title = "幻灯片".encode()
    words = [1, 4000, len(title), 0]
    if version >= 2:
        words += [effect, 700]
    if version >= 3:
        words += [0]
    if version >= 4:
        words += [0xff123456, 0xfffedcba, 7, 6, 3, 0]
    body = struct.pack("<" + "I"*len(words), *words) + title
    if version >= 3:
        body += struct.pack("<3I", 2500, effect if individual_effect is None else individual_effect, 400)
    if version >= 8:
        body += struct.pack("<4I", *timing)
    body += struct.pack("<I", len(PNG_SIGNATURE)) + PNG_SIGNATURE
    tag = ("OBSLIDE"+chr(ord("A")+version-10)).encode() if version >= 10 else f"OBSLIDE{version}".encode()
    return b"MZ" + bytes(30) + body + tag + struct.pack("<Q", len(body))


HARNESS = r"""
#include <cstdint>
#include <cstring>
#include <fstream>
#include <iostream>
#include <iterator>
#include <memory>
#include <string>
#include <vector>
#include <codecvt>
#include <locale>
#include "slideshow_rules.h"
using BYTE=unsigned char;using UINT=uint32_t;using DWORD=uint32_t;
using LONGLONG=int64_t;using LPCCH=const char*;using HANDLE=int;
constexpr HANDLE INVALID_HANDLE_VALUE=-1;
constexpr int GENERIC_READ=1,GENERIC_WRITE=2,FILE_SHARE_READ=1,OPEN_EXISTING=1,
FILE_ATTRIBUTE_TEMPORARY=1,CREATE_ALWAYS=2,FILE_END=2,MAX_PATH=260,CP_UTF8=65001,MB_ERR_INVALID_CHARS=8;
struct LARGE_INTEGER{int64_t QuadPart;};
__TIMING__
static std::vector<BYTE> input,payload;
static size_t position;
static std::vector<std::pair<const BYTE*,UINT>> frames;
static std::vector<Timing> timings;
static std::pair<const BYTE*,UINT> backgroundData={nullptr,0};
static UINT intervalMs=0,effect=0,transitionMs=0,backgroundARGB=0xff000000,
borderARGB=0xff000000,borderWidth=0,layoutFlags=7,backgroundMode=0;
static bool loopSlides=true,loopMusic=true,preview=true;
static std::wstring title,audioPath;
HANDLE CreateFileW(const wchar_t*,int access,int,void*,int,int,void*){
position=0;return access==GENERIC_READ?1:INVALID_HANDLE_VALUE;}
bool GetFileSizeEx(HANDLE,LARGE_INTEGER* size){size->QuadPart=input.size();return true;}
bool SetFilePointerEx(HANDLE,LARGE_INTEGER at,void*,int mode){
int64_t next=(mode==FILE_END?int64_t(input.size()):0)+at.QuadPart;
if(next<0||uint64_t(next)>input.size())return false;position=size_t(next);return true;}
bool ReadFile(HANDLE,void* output,DWORD count,DWORD* read,void*){
*read=UINT(std::min(size_t(count),input.size()-position));
std::memcpy(output,input.data()+position,*read);position+=*read;return true;}
bool CloseHandle(HANDLE){return true;}
#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wdeprecated-declarations"
int MultiByteToWideChar(int,int,LPCCH text,UINT size,wchar_t* out,int capacity){
try{std::wstring_convert<std::codecvt_utf8_utf16<wchar_t>> converter;
auto decoded=converter.from_bytes(text,text+size);
if(!out)return int(decoded.size());
if(capacity<int(decoded.size()))return 0;
std::copy(decoded.begin(),decoded.end(),out);return int(decoded.size());
}catch(const std::range_error&){return 0;}}
#pragma GCC diagnostic pop
bool GetTempPathW(int,wchar_t*){return false;}
bool GetTempFileNameW(const wchar_t*,const wchar_t*,int,wchar_t*){return false;}
bool WriteFile(HANDLE,const void*,UINT,DWORD*,void*){return false;}
bool DeleteFileW(const wchar_t*){return false;}
__LOADER__
int main(int argc,char** argv){
if(argc!=2)return 2;
std::ifstream stream(argv[1],std::ios::binary);
input.assign(std::istreambuf_iterator<char>(stream),{});
bool ok=loadPayload(L"memory");
std::cout<<ok<<' '<<frames.size()<<' '<<effect<<' '<<loopSlides<<' '<<loopMusic<<' '
<<title.size()<<' '<<backgroundARGB<<' '<<borderARGB<<' '<<borderWidth<<' '<<layoutFlags<<' '<<backgroundMode;
if(ok)for(const auto& timing:timings)std::cout<<' '<<timing.interval<<' '<<timing.effect<<' '<<timing.transition
<<' '<<timing.mode<<' '<<timing.step<<' '<<timing.delay<<' '<<timing.exact;
std::cout<<'\n';
}
"""


@unittest.skipUnless(shutil.which("c++"), "C++ unavailable")
class NativePayloadTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temporary.name)
        source = (ROOT / "packaging/windows/slideshow_player.cpp").read_text()
        loader = source[source.index("static uint32_t read32("):source.index("static bool decodeImage(")]
        (cls.root / "slideshow_rules.h").write_text(player_geometry("cpp"))
        timing = source[source.index("struct Timing {"):source.index("static std::vector<Timing>")]
        (cls.root / "loader.cpp").write_text(HARNESS.replace("__LOADER__", loader).replace("__TIMING__", timing))
        compiled = subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror",
                                   str(cls.root / "loader.cpp"), "-o", str(cls.root / "loader")],
                                  capture_output=True, text=True)
        if compiled.returncode:
            cls.temporary.cleanup()
            raise AssertionError(compiled.stdout + compiled.stderr)

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def load(self, data):
        path = self.root / "input.bin"
        path.write_bytes(data)
        output = subprocess.check_output([str(self.root / "loader"), str(path)], text=True)
        return [int(value) for value in output.split()]

    def test_actual_loader_accepts_all_supported_format_versions_and_effect_ids(self):
        for version in range(1, 15):
            maximum = len(EFFECTS)-1 if version == 14 else 171 if version == 13 else 167 if version == 12 else 163 if version == 11 else 158 if version == 10 else 149 if version == 9 else 128 if version == 8 else 33 if version == 7 else 27 if version == 6 else 13 if version == 5 else 9
            for effect in range(maximum+1 if version >= 2 else 1):
                with self.subTest(version=version, effect=effect):
                    actual = self.load(payload(version, effect))
                    self.assertEqual(actual[:6], [1, 1, effect, int(version < 3), int(version < 3), 3])
                    if version >= 4:
                        self.assertEqual(actual[6:11], [0xff123456, 0xfffedcba, 7, 6, 3])
                    self.assertEqual(actual[11:],
                                     ([2500, effect, 400] if version >= 3 else
                                      [4000, effect, 700 if version == 2 else 0]) + [0, 3, 30, 1])

    def test_actual_loader_rejects_new_effect_ids_in_older_formats_and_bad_lengths(self):
        for version, bad_effect in ((2, 10), (3, 10), (4, 10), (5, 14), (6, 28), (7, 34),
                                    (8, 129), (9, 150), (10, 159), (11, 164), (12, 168), (13, 172), (14, len(EFFECTS))):
            for individual in (False, True) if version >= 3 else (False,):
                with self.subTest(version=version, individual=individual):
                    data = payload(version, 0 if individual else bad_effect,
                                   individual_effect=bad_effect if individual else None)
                    self.assertEqual(self.load(data)[0], 0)
        data = payload(7, len(EFFECTS)-1)
        for length in (0, 51, len(data), 2**32-1, 2**63):
            with self.subTest(length=length):
                self.assertEqual(self.load(data[:-8] + struct.pack("<Q", length))[0], 0)
        self.assertEqual(self.load(data[:-16] + b"OBSLIDEX" + data[-8:])[0], 0)
        self.assertEqual(self.load(data[:-20] + data[-16:])[0], 0)

    def test_exported_corner_effects_are_read_by_the_actual_native_loader(self):
        from PIL import Image
        from officertools.engine.common import Job
        from officertools.engine.slideshow_native import export, player_template
        player_template()
        image = self.root / "source.png"
        Image.new("RGB", (31, 19), "red").save(image)
        for effect in EFFECTS[28:]:
            for fmt in ("exe", "scr"):
                with self.subTest(effect=effect, format=fmt):
                    result = export(Job("slideshow", {"files": str(image), "format": fmt,
                                                     "transition": effect, "loop": "0", "music-loop": "0"},
                                        self.root))
                    data = result.files[0].read_bytes()
                    self.assertEqual(data[-16:-8], PLAYER_FORMAT)
                    self.assertEqual(self.load(data)[:6], [1, 1, EFFECTS.index(effect), 0, 0, 3])
                    for path in result.files:
                        path.unlink()

    def test_step_payload_roundtrip_and_invalid_timing_rejected(self):
        from PIL import Image
        from officertools.engine.common import Job
        from officertools.engine.slideshow_native import export
        image = self.root / "step.png"
        Image.new("RGB", (31, 19), "blue").save(image)
        result = export(Job("slideshow", {"files": str(image), "format": "exe", "interval": ".5",
                                         "transition-timing": "step", "transition-step": "7",
                                         "transition-delay": "30", "transition-exact": "0"}, self.root))
        data = result.files[0].read_bytes()
        self.assertEqual(self.load(data)[11:], [500, 1, 450, 1, 7, 30, 0])
        for key, bad_values in ((3, (2,)), (4, (0, 26)), (5, (0, 4, 5001)), (6, (2,))):
            start = len(data)-16-struct.unpack_from("<Q", data, len(data)-8)[0]
            title_size = struct.unpack_from("<I", data, start+8)[0]
            offset = start+52+title_size
            for value in bad_values:
                invalid = bytearray(data)
                struct.pack_into("<I", invalid, offset+key*4, value)
                self.assertEqual(self.load(invalid)[0], 0, (key, value))
        invalid = bytearray(data)
        struct.pack_into("<I", invalid, offset+8, 451)
        self.assertEqual(self.load(invalid)[0], 0)
        for path in result.files:
            path.unlink()
