"""Archive the exact current application sources accompanying a frozen build."""
from officertools_build.paths import PROJECT_ROOT as ROOT
import hashlib
import json
import subprocess
import sys
import zipfile
from pathlib import Path



def prepare(stage):
    files = subprocess.check_output(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=ROOT
    ).decode("utf-8").split("\0")
    sources = stage / "sources"
    sources.mkdir(parents=True, exist_ok=True)
    records = {}
    archive_path = sources / "OfficerTools-source.zip"
    with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for name in sorted(set(files)):
            if not name or Path(name).name == ".DS_Store" or name == "OfficerTools.spec":
                continue
            path = ROOT / name
            if path.is_file():
                data = path.read_bytes()
                archive.writestr("OfficerTools/"+name, data)
                records[name] = hashlib.sha256(data).hexdigest()
    manifest = {
        "base_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "includes_uncommitted_sources": True,
        "archive_sha256": hashlib.sha256(archive_path.read_bytes()).hexdigest(),
        "files": records,
    }
    (sources/"OfficerTools-source-manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Archived {} current source files".format(len(records)), flush=True)


if __name__ == "__main__":
    prepare(Path(sys.argv[1]))
