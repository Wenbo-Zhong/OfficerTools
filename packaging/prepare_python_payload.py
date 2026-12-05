"""Stage Python dependency sources and notices for macOS and Linux releases."""
import importlib.metadata
import runpy
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def prepare(stage):
    sources = runpy.run_path(str(ROOT/"packaging/windows/prepare_python_sources.py"))
    sources["prepare"]()
    shutil.copytree(sources["TARGET"], stage/"sources/python-packages", dirs_exist_ok=True)
    for distribution in importlib.metadata.distributions():
        label = distribution.metadata["Name"]+"-"+distribution.version
        for relative in distribution.files or []:
            if any(token in relative.name.lower() for token in ("license", "licence", "copying", "notice")):
                path = Path(distribution.locate_file(relative))
                if path.is_file():
                    dest = stage/"licenses/python-packages"/label/str(relative).replace("../", "")
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(path, dest)
    dest = stage/"licenses/python-packages/pyclipper-1.4.0/Boost-1.0.txt"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT/"packaging/licenses/Boost-1.0.txt", dest)
    dest = stage / "licenses/jpeg-6b/README"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "packaging/licenses/jpeg-6b/README", dest)


if __name__ == "__main__":
    prepare(Path(sys.argv[1]))
