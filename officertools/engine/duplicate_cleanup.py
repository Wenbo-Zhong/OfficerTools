"""Reversible duplicate quarantine with a durable manifest and identity checks."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import uuid

from .folder_watch import fingerprint, is_local_entry


def identity(path):
    path = Path(path)
    if not is_local_entry(path) or not path.is_file():
        raise ValueError("文件不再是普通本地文件，请重新扫描。")
    before = fingerprint(path.stat())
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024*1024), b""):
            digest.update(block)
    if fingerprint(path.stat()) != before:
        raise ValueError("文件正在变化，请重新扫描。")
    return {"revision": before, "sha256": digest.hexdigest()}


def write_manifest(path, data):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.flush()
        os.fsync(stream.fileno())
        temporary = stream.name
    os.replace(temporary, path)


def quarantine(path, keep, expected, folder):
    kept = identity(keep)
    if kept["sha256"] != expected["sha256"]:
        raise ValueError("保留文件不再相同，请重新扫描。")
    return _quarantine(path, keep, expected, kept, folder)


def quarantine_photo(path, keep, expected, kept, folder, threshold=6, comparison=None):
    from .photo_match import Comparison
    comparison = comparison or Comparison(threshold=threshold)
    if identity(path) != expected or identity(keep) != kept:
        raise ValueError("文件已变化，请重新扫描。")
    if not comparison.matches(comparison.signature(path), comparison.signature(keep)):
        raise ValueError("两张图片不再满足相似条件，请重新扫描。")
    return _quarantine(path, keep, expected, kept, folder)


def _quarantine(path, keep, expected, kept, folder):
    path, keep = Path(path), Path(keep)
    if not is_local_entry(path) or not is_local_entry(keep):
        raise ValueError("文件路径已变成链接或已移除，请重新扫描。")
    path, keep, folder = path.resolve(), keep.resolve(), Path(folder).resolve()
    if path == keep:
        raise ValueError("必须保留同组中的另一个文件。")
    if identity(path) != expected or identity(keep) != kept:
        raise ValueError("文件已变化或保留文件已变化，请重新扫描。")
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / uuid.uuid4().hex
    target.mkdir()
    archived = target / ("payload-" + path.name)
    manifest = target / "manifest.json"
    data = dict(expected, original=str(path), archived=str(archived), kept=str(keep),
                kept_sha256=kept["sha256"], state="moving")
    write_manifest(manifest, data)
    # copy2 + verified copy + unlink handles different volumes and allows
    # recovery even if interrupted between the two filesystem operations.
    shutil.copy2(path, archived)
    if (identity(archived)["sha256"] != expected["sha256"] or identity(path) != expected
            or identity(keep) != kept):
        raise ValueError("复制期间文件或保留项发生变化，原文件已保留。")
    path.unlink()
    data["state"] = "quarantined"
    write_manifest(manifest, data)
    return manifest


def restore(manifest):
    manifest = Path(manifest)
    data = json.loads(manifest.read_text("utf-8"))
    original, archived = Path(data["original"]), Path(data["archived"])
    if archived.parent.resolve() != manifest.parent.resolve():
        raise ValueError("恢复记录与备份文件不对应。")
    if identity(archived)["sha256"] != data["sha256"]:
        raise ValueError("备份文件已变化，无法恢复。")
    original.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive creation never overwrites a new file at the original location.
    with original.open("xb") as output, archived.open("rb") as source:
        shutil.copyfileobj(source, output)
    shutil.copystat(archived, original)
    data["state"] = "restored"
    write_manifest(manifest, data)
    return original
