"""Poll a folder and copy stable file revisions, with a durable journal."""
from contextlib import closing
import csv
from fnmatch import fnmatch
import hashlib
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import tempfile
import time

from officertools.engine.common import Result


def is_local_entry(path):
    try:
        info = path.lstat()
        return not (stat.S_ISLNK(info.st_mode)
                    or getattr(info, "st_file_attributes", 0) & 0x400)
    except OSError:
        return False


def matching(source, patterns, cancelled):
    for directory, subdirs, filenames in os.walk(source):
        root = Path(directory)
        subdirs[:] = [name for name in subdirs if not name.startswith((".automation-", ".officertools-"))
                      and is_local_entry(root / name)]
        for name in filenames:
            if cancelled.is_set():
                return
            path = root / name
            if any(fnmatch(name, pattern) for pattern in patterns) and is_local_entry(path):
                try:
                    info = path.stat()
                    if stat.S_ISREG(info.st_mode):
                        yield path, fingerprint(info)
                except OSError:
                    continue


def fingerprint(info):
    return "{}:{}:{}:{}".format(info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)


def digest(path):
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def open_stable_source(path):
    if os.name != "nt":
        return path.open("rb")
    import ctypes
    from ctypes import wintypes
    import msvcrt

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                  ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    generic_read, share_read, open_existing = 0x80000000, 1, 3
    # Deny new writers and deletion until the copy handle closes.
    handle = kernel.CreateFileW(str(path), generic_read, share_read, None, open_existing, 0, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        descriptor = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except OSError:
        kernel.CloseHandle(handle)
        raise
    return os.fdopen(descriptor, "rb")


def copy_revision(source, dest, revision, job, overwrite):
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".officertools-", dir=dest.parent) as folder:
        staged = Path(folder) / "copy.part"
        with open_stable_source(source) as original, staged.open("wb") as output:
            if fingerprint(os.fstat(original.fileno())) != revision:
                raise OSError("来源文件仍在变化")
            while True:
                job.checkpoint()
                if job.pause.is_set():
                    raise InterruptedError("任务已暂停")
                block = original.read(1024 * 1024)
                if not block:
                    break
                output.write(block)
            if fingerprint(os.fstat(original.fileno())) != revision:
                raise OSError("来源文件仍在变化")
        shutil.copystat(source, staged)
        job.checkpoint()
        if job.pause.is_set():
            raise InterruptedError("任务已暂停")
        if fingerprint(source.stat()) != revision:
            raise OSError("来源文件已变化")
        if overwrite:
            os.replace(staged, dest)
            return dest
        sha = None
        candidate = dest
        for number in range(1000):
            try:
                if os.name == "nt":
                    staged.rename(candidate)
                else:
                    os.link(staged, candidate)
                return candidate
            except FileExistsError:
                if sha is None:
                    sha = digest(staged)
                if candidate.is_file() and is_local_entry(candidate) and digest(candidate) == sha:
                    return candidate
                suffix = "" if number == 0 else "_{}".format(number)
                candidate = dest.with_name("{}_{}{}{}".format(dest.stem, sha[:12], suffix, dest.suffix))
        raise OSError("目标文件夹中同名文件过多")


def watch_folder(job, interval=1.0):
    source = job.directory("watch-source").resolve()
    target = job.directory().resolve()
    if source == target or source in target.parents or target in source.parents:
        raise ValueError("来源和目标目录必须分开，不能互相包含。")
    journal_root = job.outdir.resolve()
    if source == journal_root or source in journal_root.parents:
        raise ValueError("请把任务输出目录设在监控来源之外，避免重复复制处理记录。")
    patterns = [item.strip() for item in job.opt("watch-pattern", "*").split(";") if item.strip()]
    if not patterns:
        raise ValueError("请至少填写一条文件名规则。")
    if job.opt("watch-preview", "1") == "1":
        report = job.outdir / "watch-preview.txt"
        with report.open("w", encoding="utf-8") as stream:
            for path, _ in matching(source, patterns, job.cancel):
                relative = path.relative_to(source)
                intended = target / relative
                conflict = "（已有同名文件）" if intended.exists() else ""
                stream.write("{} → {}{}\n".format(relative, intended, conflict))
        return Result("目录规则预览已生成。", [report])

    key = hashlib.sha256((str(source) + "\0" + str(target)).encode("utf-8")).hexdigest()[:20]
    journal = job.outdir / ("watch-" + key + ".sqlite3")
    copied = 0
    observed = {}
    retry_at = {}
    with closing(sqlite3.connect(journal, timeout=2)) as db:
        db.execute("CREATE TABLE IF NOT EXISTS revisions (path TEXT PRIMARY KEY, revision TEXT, output TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS history (moment TEXT DEFAULT CURRENT_TIMESTAMP, path TEXT, status TEXT, detail TEXT)")
        db.commit()
        job.progress(0, "目录监控已启动。关闭后可用同一来源和目标继续处理。")
        while not job.cancel.is_set():
            if job.pause.is_set():
                observed.clear()
                job.cancel.wait(interval)
                continue
            current = {}
            for path, revision in matching(source, patterns, job.cancel):
                if job.pause.is_set():
                    break
                rel = path.relative_to(source).as_posix()
                current[rel] = revision
                if observed.get(rel) != revision or retry_at.get(rel, 0) > time.monotonic():
                    continue
                row = db.execute("SELECT revision, output FROM revisions WHERE path=?", (rel,)).fetchone()
                if row and row[0] == revision and Path(row[1]).is_file():
                    continue
                destination = target / rel
                try:
                    if destination.parent.resolve() != destination.parent:
                        raise OSError("目标子目录包含链接")
                    output = copy_revision(path, destination, revision, job, job.flag("overwrite"))
                except InterruptedError:
                    break
                except OSError as exc:
                    retry_at[rel] = time.monotonic() + 10
                    with db:
                        db.execute("INSERT INTO history(path,status,detail) VALUES(?,?,?)", (rel, "retry", str(exc)))
                    job.progress(0, "{}：稍后重试，{}".format(rel, exc))
                    continue
                except Exception:
                    if job.cancel.is_set():
                        break
                    raise
                with db:
                    db.execute("INSERT OR REPLACE INTO revisions VALUES(?,?,?)", (rel, revision, str(output)))
                    db.execute("INSERT INTO history(path,status,detail) VALUES(?,?,?)", (rel, "copied", str(output)))
                retry_at.pop(rel, None)
                copied += 1
                job.progress(0, "已复制 {} → {}".format(rel, output))
            observed = current
            retry_at = {path: deadline for path, deadline in retry_at.items() if path in current}
            job.cancel.wait(interval)
        report = journal.with_suffix(".tsv")
        with report.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream, delimiter="\t")
            writer.writerow(("时间 (UTC)", "来源相对路径", "状态", "处理结果"))
            writer.writerows(db.execute("SELECT moment,path,status,detail FROM history ORDER BY rowid"))
    return Result("目录监控已停止，本次处理 {} 个文件。".format(copied), [report, journal])
