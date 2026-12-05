"""Stage the pinned native LibreOffice app, matching source and its notices."""
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STAGE = ROOT / ".toolchain/release-macos"
CACHE = ROOT / ".toolchain/macos-cache/office"
LOCK = ROOT / "packaging/macos/office-runtime-lock.json"


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def fetch(item):
    CACHE.mkdir(parents=True, exist_ok=True)
    target = CACHE / item["name"]
    if target.is_file() and digest(target) == item["sha256"]:
        return target
    local = Path(tempfile.gettempdir()) / item["name"]
    if local.is_file() and digest(local) == item["sha256"]:
        shutil.copy2(local, target)
        return target
    partial = target.with_suffix(target.suffix+".part")
    if partial.is_file() and digest(partial) == item["sha256"]:
        partial.replace(target)
        return target
    subprocess.run(["curl", "--fail", "--location", "--retry", "5", "--retry-all-errors",
                    "--connect-timeout", "20", "--max-time", "900", "--continue-at", "-",
                    "--output", str(partial), item["url"]], check=True)
    if digest(partial) != item["sha256"]:
        raise RuntimeError("LibreOffice archive SHA256 mismatch: "+item["name"])
    partial.replace(target)
    return target


def prepare():
    metadata = json.loads(LOCK.read_text("utf-8"))
    disk = fetch(metadata["binary"])
    source = fetch(metadata["source"])
    # Keep this signed nested bundle outside PyInstaller's data/binary scan.
    # Its macOS bundle normalization rewrites .app/.appex path components and
    # creates cyclic links inside LibreOffice's Quick Look extension.
    target = STAGE / "office/LibreOffice.app"
    legacy = STAGE / "vendor/LibreOffice.app"
    if legacy.exists():
        shutil.rmtree(legacy)
    with tempfile.TemporaryDirectory(prefix="officertools-office-mount-") as temporary:
        mount = Path(temporary) / "volume"
        subprocess.run(["hdiutil", "attach", "-readonly", "-nobrowse",
                        "-mountpoint", str(mount), str(disk)], check=True)
        try:
            original = mount / "LibreOffice.app"
            executable = original / "Contents/MacOS/soffice"
            version = subprocess.run([str(executable), "--version"], check=True,
                                     text=True, stdout=subprocess.PIPE).stdout.strip()
            if metadata["version"] not in version or metadata["build_id"] not in version:
                raise RuntimeError("Mounted LibreOffice version differs from the release lock: "+version)
            if target.exists():
                shutil.rmtree(target)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(original, target, symlinks=True)
        finally:
            subprocess.run(["hdiutil", "detach", str(mount)], check=True)
    sources = STAGE / "sources/libreoffice"
    sources.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, sources / source.name)
    shutil.copy2(LOCK, sources / "RUNTIME-LOCK.json")
    notices = STAGE / "licenses/libreoffice"
    notices.mkdir(parents=True, exist_ok=True)
    for name in ("LICENSE", "LICENSE.html", "NOTICE"):
        shutil.copy2(target/"Contents/Resources"/name, notices / name)
    record = {**metadata, "license": "MPL-2.0 and supplied third-party notices",
              "binary_path": "office/LibreOffice.app",
              "source_path": str((sources/source.name).relative_to(STAGE))}
    (STAGE/"components-macos-office.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
    print("Native LibreOffice runtime ready: "+str(target), flush=True)


if __name__ == "__main__":
    if sys.platform != "darwin":
        raise RuntimeError("Run LibreOffice preparation on macOS")
    prepare()
