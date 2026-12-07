"""Small shared build primitives; native extraction and signing stay per OS."""
from __future__ import annotations

from officertools_build.paths import PROJECT_ROOT as ROOT
import hashlib
import importlib.metadata
import shutil
import subprocess
import urllib.request
from pathlib import Path



def sha256(path):
    value = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def url_transfer(url, target):
    request = urllib.request.Request(url, headers={"User-Agent": "OfficerTools-release/1.0"})
    with urllib.request.urlopen(request, timeout=60) as source, target.open("wb") as dest:
        shutil.copyfileobj(source, dest)


def curl_transfer(executable="curl", *, retries=5, extra_args=(), resume=True):
    def transfer(url, target):
        program = shutil.which(executable)
        if not program:
            raise RuntimeError("curl is required to download release files")
        subprocess.run(
            [program, "--fail", "--location", "--retry", str(retries),
             "--retry-all-errors", *extra_args, *(("--continue-at", "-") if resume else ()),
             "--output", str(target), url], check=True)
    return transfer


def cached_download(url, target, expected=None, *, transfer=url_transfer):
    """Promote only complete verified files; keep interrupted transfers resumable."""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file() and (not expected or sha256(target) == expected):
        return target
    partial = target.with_suffix(target.suffix + ".part")
    if expected and partial.is_file() and sha256(partial) == expected:
        partial.replace(target)
        return target
    transfer(url, partial)
    if expected and sha256(partial) != expected:
        partial.unlink()
        raise RuntimeError("SHA256 mismatch: " + str(target))
    partial.replace(target)
    return target


def copy_python_notices(stage, distributions=None):
    """Preserve upstream layout and include supplemental pinned notices on all OSes."""
    stage = Path(stage)
    if distributions is None:
        distributions = importlib.metadata.distributions()
    for distribution in distributions:
        label = distribution.metadata["Name"] + "-" + distribution.version
        for relative in distribution.files or ():
            if any(token in relative.name.lower() for token in ("license", "licence", "copying", "notice")):
                source = Path(distribution.locate_file(relative))
                if source.is_file():
                    # Distribution records can include paths such as ../../../LICENSE.
                    parts = [part for part in relative.parts if part not in ("..", ".", "/", "\\")]
                    dest = stage / "licenses/python-packages" / label / Path(*parts)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source, dest)
    for source, relative in (
        (ROOT / "packaging/licenses/Boost-1.0.txt",
         "licenses/python-packages/pyclipper-1.4.0/Boost-1.0.txt"),
        (ROOT / "packaging/licenses/jpeg-6b/README", "licenses/jpeg-6b/README"),
    ):
        dest = stage / relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, dest)
