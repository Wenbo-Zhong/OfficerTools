"""Build the shared Windows player template on Windows, Linux or macOS."""
from officertools_build.paths import PROJECT_ROOT as ROOT, lock_path
import argparse
import json
import shutil
import subprocess
import zipfile
from pathlib import Path
from officertools_build.build_support import cached_download, sha256
from officertools.engine.slideshow_rules import player_geometry



def verify_player(target):
    """Reject stale source archives and players copied from a different build."""
    target = Path(target)
    try:
        with zipfile.ZipFile(target.parent / "source.zip") as archive:
            cpp = "packaging/windows/slideshow_player.cpp"
            if archive.read(cpp) != (ROOT / cpp).read_bytes():
                raise ValueError("player source changed")
            header = archive.read("packaging/windows/slideshow_rules.h").decode("utf-8")
            if header.replace("\r\n", "\n") != player_geometry("cpp").replace("\r\n", "\n"):
                raise ValueError("generated transition rules changed")
            metadata = archive.read("BUILD.txt").decode("utf-8").splitlines()
            if "Template SHA256: " + sha256(target) not in metadata:
                raise ValueError("player.exe and source.zip do not match")
    except (OSError, KeyError, ValueError, zipfile.BadZipFile) as exc:
        raise RuntimeError(f"Run python -m officertools_build.prepare_slideshow before packaging ({exc})") from exc


def build(target):
    compiler = shutil.which("x86_64-w64-mingw32-g++") or shutil.which("g++")
    if not compiler:
        raise RuntimeError("EXE/SCR 导出组件需用 MinGW-w64 g++ 构建；请安装 mingw-w64。")
    machine = subprocess.check_output([compiler, "-dumpmachine"], text=True).strip()
    if "mingw" not in machine or not machine.startswith("x86_64"):
        raise RuntimeError("需要 x86_64 MinGW-w64 交叉编译器，当前编译器：" + machine)
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    # The supported Windows baseline is 10. Older MinGW headers default to
    # Windows Server 2003 and hide GetTickCount64 and SetProcessDPIAware.
    flags = ["-std=c++17", "-D_WIN32_WINNT=0x0A00", "-mwindows", "-municode", "-Os", "-s", "-static",
             "-Wall", "-Wextra", "-Werror", "-finput-charset=UTF-8"]
    libraries = ["-lgdiplus", "-lole32", "-lwinmm", "-lshell32"]
    header = target.parent / "slideshow_rules.h"
    header.write_text(player_geometry("cpp"), encoding="utf-8")
    subprocess.run([compiler] + flags + ["-I", str(header.parent), str(ROOT / "packaging/windows/slideshow_player.cpp"),
                                        "-o", str(target)] + libraries, check=True)
    runtime_lock = lock_path("slideshow-runtime-lock.json")
    lock = json.loads(runtime_lock.read_text("utf-8"))
    cache = ROOT / ".toolchain/slideshow-licenses"
    cache.mkdir(parents=True, exist_ok=True)
    for name, entry in lock.items():
        path = cache / name
        cached_download(entry["url"], path, entry["sha256"])
    with zipfile.ZipFile(target.parent / "source.zip", "w", zipfile.ZIP_DEFLATED) as archive:
        for name in ("LICENSE", "officertools_build/__init__.py",
                     "officertools_build/paths.py", "officertools_build/prepare_slideshow.py", "officertools_build/build_support.py",
                     "officertools/__init__.py", "officertools/engine/__init__.py",
                     "officertools/engine/slideshow_rules.py",
                     "officertools/engine/slideshow_random.py",
                     "officertools/engine/slideshow_uneven.py",
                     "officertools/engine/slideshow_stretch.py",
                     "officertools/engine/slideshow_polygon.py",
                     "officertools/engine/slideshow_rounded.py",
                     "officertools/engine/slideshow_region.py",
                     "officertools/engine/slideshow_rotation.py",
                     "officertools/engine/slideshow_pivot.py",
                     "officertools/engine/slideshow_curl.py",
                     "officertools/engine/slideshow_pixelate.py",
                     "packaging/windows/slideshow_player.cpp", "officertools_build/locks/slideshow-runtime-lock.json"):
            archive.write(ROOT / name, name)
        archive.write(header, "packaging/windows/slideshow_rules.h")
        for name in lock:
            archive.write(cache / name, "licenses/" + name)
        archive.writestr("BUILD.txt",
            "OfficerTools native slideshow player; Copyright (C) 2026 Wenbo Zhong.\n"
            "License: AGPL-3.0-or-later. Images and music retain their respective owners' rights.\n"
            "Build player.exe with an x86_64 MinGW-w64 C++ compiler:\n"
            "x86_64-w64-mingw32-g++ " + " ".join(flags) +
            " packaging/windows/slideshow_player.cpp -o player.exe " + " ".join(libraries) + "\n"
            "The source header documents the appended media format.\n"
            "Distribute this source/license archive with exported EXE/SCR files.\n"
            "GCC libraries use GPL-3.0-or-later with GCC Runtime Library Exception 3.1;\n"
            "MinGW-w64 and winpthreads retain the notices in licenses/.\n"
            "Compiler: " + subprocess.check_output([compiler, "--version"], text=True).splitlines()[0] + "\n"
            "Template SHA256: " + sha256(target) + "\n")
    verify_player(target)
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / ".toolchain/slideshow/player.exe")
    args = parser.parse_args()
    print(build(args.output))
