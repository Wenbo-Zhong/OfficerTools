"""One dependency collection policy for CLI builds and the Windows spec."""
from __future__ import annotations

from officertools_build.paths import PROJECT_ROOT as ROOT
import argparse
import sys
from pathlib import Path


SUBMODULES = ("officertools", "pypdf", "pyzipper", "openpyxl", "fontTools.ttLib", "pyclipper")
COLLECT_ALL = ("pptx", "docx")
HIDDEN_IMPORTS = ("Cryptodome.Cipher.AES", "Cryptodome.Hash.HMAC", "Cryptodome.Protocol.KDF")
PLATFORM_IMPORTS = {
    "darwin": (),
    "linux": ("PIL._tkinter_finder",),
    "win32": ("PIL.ImageGrab", "qrcode", "barcode"),
}


def pillow_resources(platform):
    """Preserve macOS RAQM's dlopen name, which Mach-O dependency scans omit."""
    if platform != "darwin" or sys.platform != "darwin":
        return [], []
    import ctypes.util
    from PIL import features
    if not features.check("raqm"):
        return [], []
    name = ctypes.util.find_library("fribidi")
    if not name or not Path(name).is_file():
        # Statically linked Pillow wheels need no separate FriBidi binary.
        return [], []
    library = Path(name)
    license_file = library.resolve().parent.parent / "COPYING"
    if not license_file.is_file():
        raise RuntimeError("FriBidi 运行库缺少随包许可证：" + str(license_file))
    # Retain libfribidi.dylib, not the resolved libfribidi.0.dylib basename:
    # Pillow's embedded RAQM loads the former by name.
    return [(str(license_file), "licenses/fribidi")], [(str(library), ".")]


def dependency_arguments(platform):
    arguments = []
    for name in SUBMODULES:
        arguments += ["--collect-submodules", name]
    for name in COLLECT_ALL:
        arguments += ["--collect-all", name]
    for name in HIDDEN_IMPORTS + PLATFORM_IMPORTS[platform]:
        arguments += ["--hidden-import", name]
    datas, binaries = pillow_resources(platform)
    for option, resources in (("--add-data", datas), ("--add-binary", binaries)):
        for source, destination in resources:
            arguments += [option, source + ":" + destination]
    return arguments


def spec_dependencies(platform):
    from PyInstaller.utils.hooks import collect_all, collect_submodules
    datas, binaries = pillow_resources(platform)
    hidden = list(HIDDEN_IMPORTS + PLATFORM_IMPORTS[platform])
    for name in SUBMODULES:
        hidden.extend(collect_submodules(name))
    for name in COLLECT_ALL:
        # Office packages open module-dir/../templates. Keep Python directories
        # as well as templates so those paths remain traversable after freezing.
        package_data, package_binaries, package_imports = collect_all(name)
        # Keep archive paths platform-independent. PyInstaller returns
        # host separators even when collecting the same Office templates.
        datas.extend((source, Path(destination).as_posix()) for source, destination in package_data)
        binaries.extend(package_binaries)
        hidden.extend(package_imports)
    return datas, binaries, list(dict.fromkeys(hidden))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform", choices=tuple(PLATFORM_IMPORTS), required=True)
    parser.add_argument("arguments", nargs=argparse.REMAINDER)
    options = parser.parse_args()
    arguments = options.arguments
    if arguments[:1] == ["--"]:
        arguments = arguments[1:]
    from PyInstaller.__main__ import run
    # Analysis also needs the project root for application source discovery.
    run(["--paths", str(ROOT)] + dependency_arguments(options.platform) + arguments)


if __name__ == "__main__":
    main()
