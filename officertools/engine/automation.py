"""Durable folder rules shared by conversion and archive tools."""
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import threading
import time

from officertools.engine.common import Cancelled, Job
from officertools.engine.folder_watch import copy_revision, fingerprint, matching

# Each rule processes a stable input file with the tool's normal GUI parameters.
AUTOMATABLE = {
    "img-convert", "img-resize", "img-compress", "img-crop", "img-watermark",
    "img-stamp", "img-exif", "img-effect", "png-to-ico", "img-to-pdf",
    "zip-batch", "unzip-batch", "audio-convert", "video-convert",
    "office-convert", "office-to-image", "office-to-text", "dicom-preview",
    "ocr-image", "ocr-pdf",
    "pdf-split", "pdf-extract", "pdf-delete", "pdf-rotate", "pdf-crop", "pdf-nup",
    "pdf-pagenum", "pdf-watermark", "pdf-remove-watermark", "pdf-unlock",
    "pdf-lock", "pdf-optimize", "pdf-bw", "pdf-deskew", "pdf-page-master",
    "pdf-page-cut", "pdf-links", "pdf-images", "pdf-to-image", "pdf-to-text",
    "pdf-to-html", "pdf-to-word", "pdf-to-excel", "pdf-to-ppt", "pdf-to-swf", "pdf-info",
}
BATCH_TOOLS = {"pdf-merge", "img-splice", "img-to-pdf", "tiff-merge", "slideshow", "zip-batch"}
AUTOMATABLE |= BATCH_TOOLS


def path_order(value):
    return tuple((1, int(part)) if part.isdigit() else (0, part.casefold())
                 for part in re.split(r"(\d+)", value))


class QueueInUse(RuntimeError):
    pass


class AutomationQueue:
    def __init__(self, database, notify=None):
        self.database = Path(database)
        self.database.parent.mkdir(parents=True, exist_ok=True)
        self.notify = notify or (lambda text: None)
        self.cancel = threading.Event()
        self.pause = threading.Event()
        self.thread = None
        self.observed = {}
        self.groups_observed = {}
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS rules (
                    id INTEGER PRIMARY KEY, name TEXT, tool TEXT, source TEXT,
                    target TEXT, patterns TEXT, options TEXT, enabled INTEGER DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS jobs (
                    id INTEGER PRIMARY KEY, rule_id INTEGER, path TEXT, revision TEXT,
                    status TEXT, outputs TEXT DEFAULT '[]', detail TEXT DEFAULT '',
                    updated TEXT DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(rule_id,path,revision)
                );
            """)
            columns = {row["name"] for row in db.execute("PRAGMA table_info(jobs)")}
            if "inputs" not in columns:
                db.execute("ALTER TABLE jobs ADD COLUMN inputs TEXT DEFAULT '[]'")

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.database, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def add_rule(self, name, tool, source, target, patterns, options):
        if tool not in AUTOMATABLE:
            raise ValueError("此工具不支持目录自动化。")
        if not str(source).strip() or not str(target).strip():
            raise ValueError("请填写监控来源和输出目录。")
        source, target = Path(source).resolve(), Path(target).resolve()
        if not source.is_dir():
            raise ValueError("请选择已存在的监控来源目录。")
        if source == target or source in target.parents or target in source.parents:
            raise ValueError("来源和输出目录必须分开，不能互相包含。")
        if self.database == source or source in self.database.parents:
            raise ValueError("处理记录不能放在监控来源目录内。")
        patterns = ";".join(item.strip() for item in patterns.split(";") if item.strip())
        if not patterns:
            raise ValueError("请填写文件名规则，例如 *.pdf 或 *.png;*.jpg。")
        options = dict(options)
        grouping = options.get("queue-group", "single")
        if grouping not in ("single", "folder", "all") or grouping != "single" and tool not in BATCH_TOOLS:
            raise ValueError("此工具不支持所选分组方式。")
        if not .2 <= float(options.get("queue-settle", "3")) <= 3600:
            raise ValueError("等待目录稳定的时间须为 0.2～3600 秒。")
        options.pop("file", None)
        options.pop("files", None)
        # Folder automation always keeps the watched source intact.
        options["replace-original"] = "0"
        with self.connect() as db:
            cursor = db.execute("INSERT INTO rules(name,tool,source,target,patterns,options) VALUES(?,?,?,?,?,?)",
                                (name.strip() or tool, tool, str(source), str(target), patterns,
                                 json.dumps(options, ensure_ascii=False)))
            return cursor.lastrowid

    def rules(self):
        with self.connect() as db:
            return [dict(row) for row in db.execute("SELECT * FROM rules ORDER BY id")]

    def jobs(self, limit=300):
        with self.connect() as db:
            return [dict(row) for row in db.execute(
                "SELECT jobs.*,rules.name,rules.tool FROM jobs JOIN rules ON rules.id=rule_id ORDER BY jobs.id DESC LIMIT ?",
                (limit,))]

    def enable(self, rule_id, enabled):
        with self.connect() as db:
            db.execute("UPDATE rules SET enabled=? WHERE id=?", (int(enabled), rule_id))
        self.observed.clear()
        self.groups_observed.clear()

    def retry(self, ids=None):
        with self.connect() as db:
            if ids:
                db.executemany("UPDATE jobs SET status='queued', detail='' WHERE id=? AND status='failed'",
                               [(int(value),) for value in ids])
            else:
                db.execute("UPDATE jobs SET status='queued',detail='' WHERE status='failed'")

    def discover(self):
        current = {}
        group_current = {}
        for rule in self.rules():
            if not rule["enabled"]:
                continue
            source = Path(rule["source"])
            if not source.is_dir():
                self.notify(rule["name"] + "：来源目录不存在，等待目录恢复。")
                continue
            options = json.loads(rule["options"])
            grouping = options.get("queue-group", "single")
            groups = {}
            for path, revision in matching(source, rule["patterns"].split(";"), self.cancel):
                key = (rule["id"], path.relative_to(source).as_posix())
                current[key] = revision
                if grouping != "single":
                    group = path.relative_to(source).parent.as_posix() if grouping == "folder" else "."
                    groups.setdefault(group, []).append((key[1], revision))
                    continue
                if self.observed.get(key) != revision:
                    continue
                self._candidate(key, revision, [(key[1], revision)])
            for group, inputs in groups.items():
                inputs.sort(key=lambda item: path_order(item[0]))
                revision = hashlib.sha256(json.dumps(inputs, ensure_ascii=False).encode()).hexdigest()
                key = (rule["id"], "文件组："+group)
                previous = self.groups_observed.get(key)
                first_seen = previous[1] if previous and previous[0] == revision else time.monotonic()
                group_current[key] = (revision, first_seen)
                with self.connect() as db:
                    db.execute("UPDATE jobs SET status='superseded',detail='组内文件发生变化，等待重新组批' "
                               "WHERE rule_id=? AND path=? AND revision<>? AND status IN ('queued','failed')",
                               (*key, revision))
                if previous and previous[0] == revision and time.monotonic()-first_seen >= float(options.get("queue-settle", "3")):
                    self._candidate(key, revision, inputs)
        self.observed = current
        self.groups_observed = group_current

    def _candidate(self, key, revision, inputs):
        with self.connect() as db:
            db.execute("UPDATE jobs SET status='superseded',detail='来源文件已有新版本' "
                       "WHERE rule_id=? AND path=? AND revision<>? AND status IN ('queued','failed')",
                       (*key, revision))
            row = db.execute("SELECT * FROM jobs WHERE rule_id=? AND path=? AND revision=?",
                             (*key, revision)).fetchone()
            if row is None:
                db.execute("INSERT INTO jobs(rule_id,path,revision,status,inputs) VALUES(?,?,?,'queued',?)",
                           (*key, revision, json.dumps(inputs, ensure_ascii=False)))
            elif row["status"] == "done" and not all(Path(p).exists() for p in json.loads(row["outputs"])):
                db.execute("UPDATE jobs SET status='queued',detail='输出缺失，将重新处理' WHERE id=?", (row["id"],))

    def _status(self, job_id, status, detail, outputs=()):
        with self.connect() as db:
            db.execute("UPDATE jobs SET status=?,detail=?,outputs=?,updated=CURRENT_TIMESTAMP WHERE id=?",
                       (status, detail, json.dumps([str(p) for p in outputs], ensure_ascii=False), job_id))
        self.notify(detail)

    def process_next(self):
        if self.cancel.is_set() or self.pause.is_set():
            return False
        with self.connect() as db:
            row = db.execute(
                "SELECT jobs.*,rules.tool,rules.options,rules.source,rules.target FROM jobs "
                "JOIN rules ON rules.id=rule_id WHERE status='queued' AND enabled=1 ORDER BY jobs.id LIMIT 1"
            ).fetchone()
            if row is None:
                return False
            row = dict(row)
            db.execute("UPDATE jobs SET status='running', detail='正在处理' WHERE id=?", (row["id"],))
        inputs = json.loads(row["inputs"]) or [(row["path"], row["revision"])]
        source = Path(row["source"]) / inputs[0][0]
        key = hashlib.sha256((row["path"] + "\0" + row["revision"]).encode()).hexdigest()[:16]
        stem = source.stem if len(inputs) == 1 else "组合{}个文件".format(len(inputs))
        final = Path(row["target"]) / ("rule-{}".format(row["rule_id"])) / (stem[:80] + "-" + key)
        try:
            if any(not (Path(row["source"])/path).is_file()
                   or fingerprint((Path(row["source"])/path).stat()) != revision for path, revision in inputs):
                self._status(row["id"], "superseded", row["path"] + "：来源已变化，等待新版本。")
                return True
            if final.parent.resolve() != final.parent:
                raise ValueError("输出子目录包含链接，请使用普通目录。")
            final.parent.mkdir(parents=True, exist_ok=True)
            manifest = final / ".automation-result.json"
            if manifest.is_file():
                recorded = json.loads(manifest.read_text("utf-8"))
                outputs = [final / name for name in recorded["files"]]
                if outputs and all(path.exists() for path in outputs):
                    self._status(row["id"], "done", recorded["message"], outputs)
                    return True
            with tempfile.TemporaryDirectory(prefix=".automation-", dir=final.parent) as temp:
                temp = Path(temp)
                snapshots = [temp/"input"/relative for relative, _ in inputs]
                child_options = dict(json.loads(row["options"]), file=str(snapshots[0]) if len(inputs) == 1 else "",
                                     files="|".join(str(path) for path in snapshots), **{"archive-root": str(temp/"input")})
                child = Job(row["tool"], child_options, temp / "output",
                            progress=lambda value, text: self.notify(row["path"] + "：" + text),
                            cancel=self.cancel)
                child.pause = self.pause
                child.cooperative_pause = True
                for (relative, revision), snapshot in zip(inputs, snapshots):
                    child.checkpoint()
                    copy_revision(Path(row["source"])/relative, snapshot, revision, child, False)
                from officertools.engine.dispatch import run
                result = run(child)
                child.checkpoint()
                outputs = [Path(path) for path in result.files]
                if not outputs or any(not path.exists() or child.outdir not in path.parents for path in outputs):
                    raise RuntimeError("工具没有生成完整输出：" + result.message)
                relative = [str(path.relative_to(child.outdir)) for path in outputs]
                (child.outdir / ".automation-result.json").write_text(
                    json.dumps({"files": relative, "message": result.message}, ensure_ascii=False), encoding="utf-8")
                if final.exists():
                    shutil.rmtree(final)
                child.outdir.rename(final)
                self._status(row["id"], "done", row["path"] + "：" + result.message,
                             [final / name for name in relative])
        except (Cancelled, InterruptedError):
            self._status(row["id"], "queued", row["path"] + "：已停止，重新启动后继续。")
        except Exception as exc:
            self._status(row["id"], "failed", row["path"] + "：失败，" + str(exc))
        return True

    @contextmanager
    def lock(self):
        with self.database.with_suffix(".lock").open("a+b") as stream:
            stream.seek(0)
            stream.write(b"0")
            stream.flush()
            stream.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise QueueInUse("另一个 OfficerTools 进程正在执行此队列，请先在该窗口停止。") from exc
            try:
                yield
            finally:
                stream.seek(0)
                if os.name == "nt":
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(stream, fcntl.LOCK_UN)

    def start(self, interval=1):
        if self.thread and self.thread.is_alive():
            if self.cancel.is_set():
                self.notify("正在停止当前任务，请稍后再次点击开始。")
            else:
                self.pause.clear()
            return
        self.cancel.clear()
        self.pause.clear()

        def worker():
            try:
                with self.lock():
                    with self.connect() as db:
                        db.execute("UPDATE jobs SET status='queued',detail='恢复未完成任务' WHERE status='running'")
                    self.notify("目录自动化已启动。")
                    while not self.cancel.is_set():
                        if not self.pause.is_set():
                            self.discover()
                            self.process_next()
                        self.cancel.wait(interval)
            except QueueInUse as exc:
                self.notify(str(exc))
            except Exception as exc:
                self.notify("目录自动化已停止：" + str(exc))
            finally:
                self.observed.clear()
                self.groups_observed.clear()

        self.thread = threading.Thread(target=worker, daemon=True)
        self.thread.start()

    def stop(self):
        self.cancel.set()
