"""Build the shared Windows player template on Windows, Linux or macOS."""
import argparse
import hashlib
import json
import shutil
import subprocess
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def build(target):
    compiler = shutil.which("x86_64-w64-mingw32-g++") or shutil.which("g++")
    if not compiler:
        raise RuntimeError("EXE/SCR 导出组件需用 MinGW-w64 g++ 构建；请安装 mingw-w64。")
    machine = subprocess.check_output([compiler, "-dumpmachine"], text=True).strip()
    if "mingw" not in machine or not machine.startswith("x86_64"):
        raise RuntimeError("需要 x86_64 MinGW-w64 交叉编译器，当前编译器：" + machine)
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    flags = ["-std=c++17", "-mwindows", "-municode", "-Os", "-s", "-static",
             "-Wall", "-Wextra", "-Werror", "-finput-charset=UTF-8"]
    libraries = ["-lgdiplus", "-lole32", "-lwinmm", "-lshell32"]
    subprocess.run([compiler] + flags + [str(ROOT / "packaging/windows/slideshow_player.cpp"),
                                        "-o", str(target)] + libraries, check=True)
    lock_path = ROOT / "packaging/windows/slideshow-runtime-lock.json"
    lock = json.loads(lock_path.read_text("utf-8"))
    cache = ROOT / ".toolchain/slideshow-licenses"
    cache.mkdir(parents=True, exist_ok=True)
    for name, entry in lock.items():
        path = cache / name
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != entry["sha256"]:
            with urllib.request.urlopen(entry["url"], timeout=60) as response:
                data = response.read()
            if hashlib.sha256(data).hexdigest() != entry["sha256"]:
                raise RuntimeError("Native runtime license hash mismatch: " + name)
            path.write_bytes(data)
    with zipfile.ZipFile(target.parent / "source.zip", "w", zipfile.ZIP_DEFLATED) as archive:
        for name in ("LICENSE", "packaging/prepare_slideshow.py",
                     "packaging/windows/slideshow_player.cpp", "packaging/windows/slideshow-runtime-lock.json"):
            archive.write(ROOT / name, name)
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
            "Template SHA256: " + hashlib.sha256(target.read_bytes()).hexdigest() + "\n")
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / ".toolchain/slideshow/player.exe")
    args = parser.parse_args()
    print(build(args.output))
