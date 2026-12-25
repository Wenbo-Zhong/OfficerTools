"""Build the ScreenCaptureKit acquisition helper for bundled Mac applications."""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path
from officertools_build.paths import PROJECT_ROOT


def build_capture(target):
    if sys.platform != "darwin":
        raise RuntimeError("Mac 录屏组件必须在 macOS 上构建。")
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["xcrun", "swiftc", "-parse-as-library", "-O",
                    str(PROJECT_ROOT / "packaging/macos/recording_capture.swift"),
                    "-o", str(target)], check=True)
    return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default=".toolchain/release-macos/media-bin/officertools-capture")
    args = parser.parse_args()
    print(build_capture(args.output))


if __name__ == "__main__":
    main()
