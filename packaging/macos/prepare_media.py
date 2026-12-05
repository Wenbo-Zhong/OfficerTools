"""Stage installed Homebrew media tools with their exact sources and notices."""
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[2]
STAGE = ROOT / ".toolchain/release-macos"
CACHE = ROOT / ".toolchain/macos-cache/media"

def stage_copy(source, target):
    # Homebrew files can be read-only. Replace the staged copy atomically so
    # preparation can resume without changing the installed source file.
    with tempfile.TemporaryDirectory(dir=target.parent) as temporary:
        staged = Path(temporary) / target.name
        shutil.copy2(source, staged)
        staged.replace(target)


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def source_archive(cellar, metadata):
    sources = [item for item in metadata.get("packages", [])
               if item.get("SPDXID", "").endswith("-src")]
    if len(sources) != 1:
        raise RuntimeError("Cannot identify installed source: " + str(cellar))
    source = sources[0]
    formula = cellar / ".brew" / (cellar.parent.name + ".rb")
    text = formula.read_text("utf-8")
    url = source["downloadLocation"]
    target_dir = CACHE / (cellar.parent.name+"-"+cellar.name)
    target_dir.mkdir(parents=True, exist_ok=True)
    if url.endswith(".git"):
        revision = re.search(r'revision:\s*"([0-9a-f]{40})"', text)
        if not revision:
            raise RuntimeError("Installed Git source revision is missing: " + str(formula))
        revision = revision[1]
        target = target_dir / (cellar.parent.name+"-"+revision+".tar.gz")
        if not target.is_file():
            checkout = target_dir / "checkout"
            if not (checkout / ".git").is_dir():
                subprocess.run(["git", "init", str(checkout)], check=True)
            subprocess.run(["git", "-C", str(checkout), "fetch", "--depth=1", url, revision], check=True)
            subprocess.run(["git", "-C", str(checkout), "archive", "--format=tar.gz",
                            "--output="+str(target), revision], check=True)
        return target, {**source, "revision": revision, "sha256": digest(target)}
    name = Path(urlparse(url).path).name
    matches = [item for item in metadata.get("files", []) if item["fileName"] == name]
    checksums = [check["checksumValue"] for item in matches for check in item.get("checksums", [])
                 if check["algorithm"] == "SHA256"]
    if not checksums:
        # Some installed SBOMs omit source checksums; the formula archived
        # alongside that installed keg still pins the exact source archive.
        match = re.search(r'\burl\s+"'+re.escape(url)+r'"[\s\S]*?\bsha256\s+"([0-9a-f]{64})"', text)
        checksums = [match[1]] if match else []
    if len(set(checksums)) != 1:
        raise RuntimeError("Installed source SHA256 is missing: " + str(cellar))
    expected = checksums[0]
    target = target_dir / name
    if not target.is_file() or digest(target) != expected:
        partial = target.with_suffix(target.suffix+".part")
        mirrors = re.findall(r'^\s*mirror\s+"([^"]+)"', text, re.MULTILINE)
        candidates = list(dict.fromkeys([*mirrors, url]))
        for index, candidate in enumerate(candidates):
            try:
                subprocess.run(["curl", "--fail", "--location", "--retry", "2", "--retry-all-errors",
                                "--connect-timeout", "20", "--max-time", "240",
                                "--output", str(partial), candidate], check=True)
            except subprocess.CalledProcessError:
                if index == len(candidates)-1:
                    raise
                continue
            if digest(partial) != expected:
                raise RuntimeError("Installed source SHA256 mismatch: " + candidate)
            partial.replace(target)
            break
    return target, {**source, "sha256": expected}


def prepare():
    pending = []
    target_bin = STAGE / "media-bin"
    target_bin.mkdir(parents=True, exist_ok=True)
    for name in ("ffmpeg", "ffprobe", "cjpeg"):
        executable = shutil.which(name)
        if not executable:
            raise RuntimeError("Install the media runtime first: brew install ffmpeg")
        source = Path(executable).resolve()
        stage_copy(source, target_bin / name)
        pending.append((source, source.parent, ()))
    seen, cellars = set(), set()
    while pending:
        binary, executable_dir, inherited = pending.pop()
        if binary in seen:
            continue
        seen.add(binary)
        cellar = next((parent for parent in binary.parents
                       if (parent/"INSTALL_RECEIPT.json").is_file()), None)
        if cellar is None:
            raise RuntimeError("Media dependency has no installed source metadata: " + str(binary))
        cellars.add(cellar)
        output = subprocess.run(["otool", "-L", str(binary)], check=True, text=True,
                                stdout=subprocess.PIPE).stdout
        runpaths = inherited
        if "@rpath/" in output:
            commands = subprocess.run(["otool", "-l", str(binary)], check=True, text=True,
                                      stdout=subprocess.PIPE).stdout
            declared = re.findall(r"cmd LC_RPATH\s+cmdsize \d+\s+path (.*?) \(offset", commands)
            runpaths = tuple(Path(path.replace("@loader_path", str(binary.parent))
                                      .replace("@executable_path", str(executable_dir)))
                             for path in declared)+inherited
        for line in output.splitlines()[1:]:
            dependency = line.strip().split(" (", 1)[0]
            if dependency.startswith(("/System/", "/usr/lib/")):
                continue
            if dependency.startswith("@rpath/"):
                candidates = [folder/dependency[len("@rpath/"):] for folder in runpaths]
                resolved = next((path for path in candidates if path.is_file()), None)
                if resolved is None:
                    raise RuntimeError("Unresolved media runtime path: " + dependency)
                dependency = str(resolved)
            dependency = dependency.replace("@loader_path", str(binary.parent)).replace(
                "@executable_path", str(executable_dir))
            if not dependency.startswith("/"):
                raise RuntimeError("Unresolved media dependency: " + dependency)
            pending.append((Path(dependency).resolve(), executable_dir, runpaths))
    components = []
    for cellar in sorted(cellars):
        metadata = json.loads((cellar/"sbom.spdx.json").read_text("utf-8"))
        archive, source = source_archive(cellar, metadata)
        label = cellar.parent.name+"-"+cellar.name
        notices = STAGE / "licenses/media" / label
        notices.mkdir(parents=True, exist_ok=True)
        for path in cellar.iterdir():
            if path.is_file() and any(token in path.name.lower() for token in ("license", "copying", "notice")):
                stage_copy(path, notices / path.name)
        stage_copy(cellar/"sbom.spdx.json", notices / "installed-sbom.spdx.json")
        stage_copy(cellar/".brew"/(cellar.parent.name+".rb"), notices / "installed-formula.rb")
        source_dir = STAGE / "sources/media" / label
        source_dir.mkdir(parents=True, exist_ok=True)
        stage_copy(archive, source_dir / archive.name)
        components.append({"name": cellar.parent.name, "installed_version": cellar.name,
                           "source": source,
                           "source_file": str((source_dir/archive.name).relative_to(STAGE)),
                           "binary_files": [{"installed_path": str(path), "sha256": digest(path)}
                                            for path in sorted(seen) if cellar in path.parents],
                           "license_files": [str(path.relative_to(STAGE)) for path in notices.iterdir()]})
    (STAGE/"components-macos-media.json").write_text(json.dumps(components, ensure_ascii=False, indent=2),
                                                    encoding="utf-8")
    print("macOS media runtime ready: "+str(target_bin))


if __name__ == "__main__":
    if sys.platform != "darwin":
        raise RuntimeError("Run this preparation on macOS")
    prepare()
