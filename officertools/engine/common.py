# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Dict, List, Optional
from officertools.paths import application_root
from officertools.runtime import child_launch_options


class Cancelled(RuntimeError):
    pass


_current = threading.local()


def checkpoint():
    job=getattr(_current,"job",None)
    if job: job.checkpoint()


class InputPaths(list):
    def __iter__(self):
        for item in super().__iter__():
            checkpoint()
            yield item


class Job(object):
    def __init__(self, tool, opts, outdir, progress=None, cancel=None):
        self.tool = tool
        self.opts: Dict[str, str] = opts
        self.outdir = Path(outdir)
        self.outdir.mkdir(parents=True, exist_ok=True)
        self.progress = progress or (lambda value, message: None)
        self.cancel = cancel or threading.Event()
        self.pause = threading.Event()
        self.cooperative_pause = False
        self.progress_value = 0

    def checkpoint(self, value=None, message=""):
        while self.cooperative_pause and self.pause.is_set() and not self.cancel.is_set():
            self.cancel.wait(.1)
        if self.cancel.is_set():
            raise Cancelled("任务已取消，已完成的输出会保留。")
        if value is not None:
            self.progress_value = value
            self.progress(value, message)

    def opt(self, key, default=""):
        return (self.opts.get(key) or default).strip()

    def files(self, key="files"):
        raw = self.opts.get(key) or ""
        paths = [Path(p) for p in raw.split("|") if p.strip()]
        missing = [str(p) for p in paths if not p.is_file()]
        if missing:
            raise RuntimeError("找不到文件：\n" + "\n".join(missing))
        return InputPaths(paths)

    def file(self, key="file"):
        paths = self.files(key)
        if not paths:
            raise RuntimeError("请选择文件。")
        return paths[0]

    def directory(self, key="dir"):
        raw = self.opt(key)
        if not raw:
            raise RuntimeError("请选择文件夹。")
        path = Path(raw)
        if not path.is_dir():
            raise RuntimeError("找不到文件夹：" + str(path))
        return path

    def flag(self, key, default=False):
        return self.opt(key, "1" if default else "0") in ("1", "true", "yes", "on")

    def number(self, key, default=0.0):
        raw = self.opt(key)
        if not raw:
            return float(default)
        return float(raw)


class Result(object):
    def __init__(self, message, files=None):
        self.message = message
        self.files = files or []  # type: List[Path]


def which(name: str) -> Optional[str]:
    return shutil.which(name)


def run_cmd(args: List[str], cwd: Optional[str] = None, env: Optional[dict] = None,
            input_chunks=None) -> str:
    from .process_control import controller_class, communicate
    controller_type = controller_class()
    options = child_launch_options(args[0], env, root=application_root())
    options.update(controller_type.spawn_options)
    job = getattr(_current, "job", None)
    if job:
        job.checkpoint()
    streaming = input_chunks is not None
    pipe_options = {"stdin": subprocess.PIPE} if streaming else {
        "universal_newlines": True, "encoding": "utf-8", "errors": "replace"}
    proc = subprocess.Popen(
        args,
        cwd=cwd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        **pipe_options,
        **options,
    )
    try:
        controller = controller_type(proc)
    except BaseException:
        proc.kill()
        proc.communicate()
        raise
    stopped, failed = threading.Event(), threading.Event()
    errors, writer = [], None
    if streaming:
        pipe, proc.stdin = proc.stdin, None

        def write_input():
            # The writer inherits the task's cooperative pause/cancel checks.
            _current.job = job
            iterator = None
            try:
                iterator = iter(input_chunks)
                while not stopped.is_set():
                    if job:
                        job.checkpoint()
                    try:
                        chunk = next(iterator)
                    except StopIteration:
                        break
                    if stopped.is_set():
                        break
                    pipe.write(chunk)
            except BaseException as error:
                errors.append(error)
                failed.set()
            finally:
                try:
                    pipe.close()
                except BrokenPipeError as error:
                    errors.append(error)
                    failed.set()
                finally:
                    try:
                        if iterator is not None and hasattr(iterator, "close"):
                            iterator.close()
                    except BaseException as error:
                        errors.append(error)
                        failed.set()
                    finally:
                        del _current.job

        writer = threading.Thread(target=write_input, name="conversion-input")
        try:
            writer.start()
        except BaseException:
            controller.kill()
            pipe.close()
            proc.communicate()
            controller.close()
            raise
    try:
        output = communicate(proc, job, controller, failed if streaming else None)
    finally:
        stopped.set()
        if writer:
            writer.join()
    if isinstance(output, bytes):
        output = output.decode("utf-8", errors="replace")
    if errors and not isinstance(errors[0], BrokenPipeError):
        raise errors[0]
    if proc.returncode != 0:
        raise RuntimeError((output or "命令失败")[-4000:])
    if errors:
        raise RuntimeError("转换程序提前关闭了输入，任务未完成。\n" + (output or "")[-4000:])
    return output or ""


def find_tool(names) -> Optional[str]:
    root = application_root()
    for name in names:
        for directory in (root / "vendor/Library/bin", root / "vendor/ghostscript/bin", root / "vendor/tesseract/bin"):
            filename = name + ".exe" if sys.platform == "win32" and not name.endswith(".exe") else name
            candidate = directory / filename
            if candidate.is_file():
                return str(candidate)
    for name in names:
        found = which(name)
        if found:
            return found
    return None


def safe_stem(path: Path) -> str:
    stem = path.stem
    cleaned = "".join(ch if ch not in '<>:"/\\|?*' else "_" for ch in stem)
    return cleaned or "output"


def unique(path: Path) -> Path:
    if not path.exists():
        return path
    for i in range(1, 10000):
        cand = path.with_name(path.stem + "_" + str(i) + path.suffix)
        if not cand.exists():
            return cand
    return path


def open_folder(path: Path) -> None:
    path = path.resolve()
    if os.name == "nt":
        os.startfile(str(path))  # type: ignore[attr-defined]
    elif sys_platform() == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


def sys_platform() -> str:
    import sys
    return sys.platform
