"""Chm_tool operations."""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from officertools.engine.common import Job, Result, find_tool, run_cmd, safe_stem, unique


def chm_to_pdf(job: Job) -> Result:
    from officertools.engine.chm import chapters_to_pdf
    path = job.file()
    with tempfile.TemporaryDirectory(prefix="officertools-chm-") as temp:
        work = Path(temp)
        seven = find_tool(["7zz", "7z", "7za"])
        if seven:
            run_cmd([seven, "x", "-y", "-o"+str(work), str(path)])
        elif sys.platform == "win32" and find_tool(["hh"]):
            run_cmd([find_tool(["hh"]), "-decompile", str(work), str(path)])
        else:
            raise RuntimeError("解压 CHM 需要 7-Zip（7zz 或 7z）；Windows 也可使用系统 hh.exe。")
        dest = unique(job.outdir/(safe_stem(path)+".pdf"))
        report = chapters_to_pdf(job, work, dest)
    message = "已按 CHM 目录顺序生成含书签、正文、表格、图片及跨章节链接的 PDF。"
    if report["toc_pages"]:
        message += "\n已插入 {} 页可点击目录。".format(report["toc_pages"])
    if report["missing"]:
        action = "已保留对应空白页和书签" if job.flag("chm-keep-missing") else "已跳过"
        message += "\n目录中有 {} 个章节文件缺失，{}。\n{}".format(
            len(report["missing"]), action, "\n".join(report["missing"][:20]))
    if report["missing_anchors"]:
        message += "\n目录中有 {} 个锚点未定位，已指向对应章节开头。\n{}".format(
            len(report["missing_anchors"]), "\n".join(report["missing_anchors"][:20]))
    if report["unresolved"]:
        message += "\n以下 {} 个链接未找到目标，已跳过：\n{}".format(len(report["unresolved"]), "\n".join(report["unresolved"][:20]))
    if report["script_chapters"] and (report["renderer"] != "chromium" or not job.flag("chm-scripts")):
        message += "\n{} 个章节含脚本，本次未执行；动态正文可选择 Chromium 并勾选执行章节脚本。".format(report["script_chapters"])
    return Result(message, [dest])
