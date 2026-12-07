"""Environment and launch flags shared by short commands and local servers."""
from __future__ import annotations

import os
from pathlib import Path

from officertools.paths import application_root
from officertools.platform_support import platform_profile


def child_environment(program, overrides=None, *, root=None, platform=None,
                      extra_library_dirs=(), isolated_llama=False):
    profile = platform_profile(platform)
    root = Path(root) if root is not None else application_root()
    program = Path(program).resolve()
    environment = os.environ.copy()
    if profile.name == "linux":
        libraries = [root / "vendor/lib", *extra_library_dirs,
                     root / "vendor/llama.cpp/cpu/lib"]
        libraries = [str(path) for path in libraries if Path(path).is_dir()]
        if libraries:
            existing = environment.get("LD_LIBRARY_PATH")
            environment["LD_LIBRARY_PATH"] = ":".join(libraries + ([existing] if existing else []))
        poppler = root / "vendor/share/poppler"
        if poppler.is_dir():
            environment["POPPLER_DATADIR"] = str(poppler)
        fonts = root / "vendor/etc/fonts"
        if fonts.is_dir():
            environment["FONTCONFIG_PATH"] = str(fonts)
            if (fonts / "fonts.conf").is_file():
                environment["FONTCONFIG_FILE"] = str(fonts / "fonts.conf")
        ghostscript = root / "vendor/ghostscript/share/ghostscript"
        resources = sorted(ghostscript.glob("*/Resource"))
        if resources:
            environment["GS_LIB"] = str(resources[-1])
    elif (profile.name == "win32" and program.parent.name == "bin"
          and program.parent.parent.name == "Library"
          and program.parent.parent.parent.name == "vendor"):
        vendor = program.parent.parent.parent
        environment["FONTCONFIG_PATH"] = str(vendor / "Library/etc/fonts")
        environment["FONTCONFIG_FILE"] = str(vendor / "Library/etc/fonts/fonts.conf")
        environment["POPPLER_DATADIR"] = str(vendor / "share/poppler")
    if overrides is not None:
        environment.update(overrides)
    if isolated_llama:
        # Neither inherited settings nor explicit overrides may inject endpoints.
        environment = {key: value for key, value in environment.items()
                       if not key.startswith(("LLAMA_ARG_", "LLAMA_SERVER_"))}
    return environment


def child_spawn_options(platform=None):
    # Process-tree controllers add their own group/suspended-launch flags.
    return {"creationflags": 0x08000000} if platform_profile(platform).name == "win32" else {}


def child_launch_options(program, overrides=None, **environment_options):
    options = child_spawn_options(environment_options.get("platform"))
    options["env"] = child_environment(program, overrides, **environment_options)
    return options
