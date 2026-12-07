"""One dependency collection policy for CLI builds and the Windows spec."""
from __future__ import annotations

from officertools_build.paths import PROJECT_ROOT as ROOT
import argparse


SUBMODULES = ("officertools", "pypdf", "pyzipper", "openpyxl", "fontTools.ttLib", "pyclipper")
COLLECT_ALL = ("pptx",)
HIDDEN_IMPORTS = ("Cryptodome.Cipher.AES", "Cryptodome.Hash.HMAC", "Cryptodome.Protocol.KDF")
PLATFORM_IMPORTS = {
    "darwin": (),
    "linux": ("PIL._tkinter_finder",),
    "win32": ("PIL.ImageGrab", "qrcode", "barcode"),
}


def dependency_arguments(platform):
    arguments = []
    for name in SUBMODULES:
        arguments += ["--collect-submodules", name]
    for name in COLLECT_ALL:
        arguments += ["--collect-all", name]
    for name in HIDDEN_IMPORTS + PLATFORM_IMPORTS[platform]:
        arguments += ["--hidden-import", name]
    return arguments


def spec_dependencies(platform):
    from PyInstaller.utils.hooks import collect_all, collect_submodules
    datas, binaries = [], []
    hidden = list(HIDDEN_IMPORTS + PLATFORM_IMPORTS[platform])
    for name in SUBMODULES:
        hidden.extend(collect_submodules(name))
    for name in COLLECT_ALL:
        # python-pptx opens oxml/../templates; collect_all retains Python dirs too.
        package_data, package_binaries, package_imports = collect_all(name)
        datas.extend(package_data)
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
