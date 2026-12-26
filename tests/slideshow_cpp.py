"""Build the generated C++ slideshow probes in each test's temporary directory."""
import os
import subprocess
from pathlib import Path


def compile_harness(source: Path, *, check: bool = False):
    flags = ["-std=c++17", "-Wall", "-Wextra", "-Werror"]
    if os.name == "nt":
        # Match the Windows player build. An unrelated MinGW runtime on PATH
        # can otherwise prevent the probe from even reaching main().
        flags.append("-static")
        # Pixel buffers and packed integers must leave stdout byte-for-byte.
        # The Windows CRT would otherwise expand every 0x0a to 0x0d 0x0a.
        header = source.with_suffix(".stdout.h")
        header.write_text("""
#include <cstdio>
#include <cstdlib>
#include <fcntl.h>
#include <io.h>
namespace {
struct BinaryStdout {
    BinaryStdout() {
        if (_setmode(_fileno(stdout), _O_BINARY) == -1) std::abort();
    }
} binaryStdout;
}
""", encoding="ascii")
        flags.extend(["-include", str(header)])
    return subprocess.run(["c++", *flags, str(source), "-o", str(source.with_suffix(""))],
                          capture_output=True, text=True, check=check)
