"""Stage Python dependency sources and notices for macOS and Linux releases."""
import shutil
import sys
from pathlib import Path
from officertools_build.build_support import copy_python_notices
from officertools_build.python_sources import prepare as prepare_sources, TARGET as SOURCE_TARGET

def prepare(stage):
    stage = Path(stage)
    prepare_sources()
    shutil.copytree(SOURCE_TARGET, stage/"sources/python-packages", dirs_exist_ok=True)
    copy_python_notices(stage)


if __name__ == "__main__":
    prepare(Path(sys.argv[1]))
