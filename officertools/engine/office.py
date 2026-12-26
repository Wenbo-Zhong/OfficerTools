"""Office operations."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from officertools.engine.common import Job, Result, find_tool, run_cmd, safe_stem, unique
from officertools.engine.pdf.basic import _write_docx
from officertools.engine.raster import render_pdf

OFFICE_FORMATS = {
    "pdf": "pdf", "docx": "docx:Office Open XML Text", "doc": "doc:MS Word 97",
    "odt": "odt:writer8", "rtf": "rtf:Rich Text Format", "txt": "txt:Text",
    "html": "html", "xlsx": "xlsx:Calc MS Excel 2007 XML", "xls": "xls:MS Excel 97",
    "ods": "ods:calc8", "pptx": "pptx:Impress MS PowerPoint 2007 XML",
    "ppt": "ppt:MS PowerPoint 97", "odp": "odp:impress8", "epub": "epub:EPUB",
}


def _strip_ns(blob: bytes) -> str:
    try:
        root = ET.fromstring(blob)
    except ET.ParseError:
        return ""
    texts = []
    for node in root.iter():
        if node.text and node.text.strip():
            texts.append(node.text.strip())
        if node.tail and node.tail.strip():
            texts.append(node.tail.strip())
    return "\n".join(texts)


def office_text_from(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in (".txt", ".md", ".csv", ".log"):
        return path.read_text(encoding="utf-8", errors="replace")
    if suffix in (".html", ".htm", ".xml"):
        return _strip_ns(path.read_bytes())
    if suffix == ".docx":
        with zipfile.ZipFile(str(path)) as zf:
            return _strip_ns(zf.read("word/document.xml"))
    if suffix == ".xlsx":
        with zipfile.ZipFile(str(path)) as zf:
            shared = []
            if "xl/sharedStrings.xml" in zf.namelist():
                root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                for si in root:
                    shared.append("".join(si.itertext()))
            parts = []
            for name in zf.namelist():
                if name.startswith("xl/worksheets/") and name.endswith(".xml"):
                    parts.append(_strip_ns(zf.read(name)))
            return "\n".join(shared + parts)
    if suffix == ".pptx":
        with zipfile.ZipFile(str(path)) as zf:
            parts = []
            for name in sorted(zf.namelist()):
                if name.startswith("ppt/slides/slide") and name.endswith(".xml"):
                    parts.append(_strip_ns(zf.read(name)))
            return "\n\n".join(parts)
    raise RuntimeError("不能直接读取这种文档：" + suffix)


def office_to_text(job: Job) -> Result:
    outputs = []
    for path in job.files():
        text = office_text_from(path)
        dest = job.outdir / (safe_stem(path) + ".txt")
        dest.write_text(text, encoding="utf-8")
        outputs.append(dest)
    return Result("已提取文本。", outputs)


def _soffice(job=None):
    if job and job.opt("component"):
        return str(job.file("component"))
    found=find_tool(["soffice", "libreoffice"])
    if found: return found
    if sys.platform == "darwin":
        from officertools.paths import application_root
        candidates = [application_root()/"office/LibreOffice.app/Contents/MacOS/soffice",
                      application_root()/"vendor/LibreOffice.app/Contents/MacOS/soffice",
                      Path("/Applications/LibreOffice.app/Contents/MacOS/soffice"),
                      Path.home()/"Applications/LibreOffice.app/Contents/MacOS/soffice",
                      application_root()/".toolchain/LibreOffice.app/Contents/MacOS/soffice"]
        return next((str(path) for path in candidates if path.is_file()), None)
    if sys.platform=="win32":
        candidates=[]
        for key in ("PROGRAMFILES","PROGRAMFILES(X86)","LOCALAPPDATA"):
            base=os.environ.get(key)
            if base:
                for folder in ("LibreOffice","OpenOffice 4"):
                    candidates.append(Path(base)/folder/"program/soffice.exe")
        import winreg
        for hive in (winreg.HKEY_CURRENT_USER,winreg.HKEY_LOCAL_MACHINE):
            for view in (winreg.KEY_WOW64_64KEY,winreg.KEY_WOW64_32KEY):
                try:
                    with winreg.OpenKey(hive,r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\soffice.exe",0,winreg.KEY_READ|view) as key:
                        candidates.append(Path(winreg.QueryValue(key,None).strip('"')))
                except OSError:
                    pass
        return next((str(p) for p in candidates if p.is_file()),None)
    return None


def convert_office_file(job, path, fmt, destination):
    """Use an isolated profile and staging folder; never accept stale outputs."""
    job.checkpoint()
    if fmt not in OFFICE_FORMATS:
        raise ValueError("不支持的目标格式：" + fmt)
    soffice = _soffice(job)
    if not soffice:
        raise RuntimeError("未找到可用的文档转换组件。请在「文档转换程序」中选择本地转换程序。")
    with tempfile.TemporaryDirectory(prefix="officertools-office-") as temp:
        folder = Path(temp)
        source = folder/("input"+path.suffix)
        shutil.copy2(path, source)
        profile = (folder/"profile").as_uri()
        output = folder/"converted"
        output.mkdir()
        from officertools.engine.office_fonts import font_environment
        fonts = font_environment(source, folder)
        arguments = [soffice, "-env:UserInstallation="+profile, "--headless", "--nologo",
                     "--nodefault", "--nolockcheck", "--convert-to", OFFICE_FORMATS[fmt],
                     "--outdir", str(output), str(source)]
        report = run_cmd(arguments, env=fonts) if fonts else run_cmd(arguments)
        staged = output/("input."+fmt)
        if not staged.is_file() or not staged.stat().st_size:
            raise RuntimeError("{} 无法转换为 {}；请确认源文档与目标类型兼容。\n{}".format(path.name, fmt, report[-1800:]))
        if fmt == "doc":
            with staged.open("rb") as stream:
                if stream.read(8) != bytes.fromhex("D0CF11E0A1B11AE1"):
                    raise RuntimeError("转换程序未生成有效的旧版 DOC 文件。")
        job.checkpoint()
        if fmt == "html":
            # LibreOffice may emit linked images. Publish a dedicated folder to
            # keep its relative resources intact even when filenames collide.
            target = unique(destination.with_suffix(""))
            shutil.copytree(output, target)
            return target/"input.html"
        destination = unique(destination)
        shutil.copy2(staged, destination)
        return destination


def office_convert(job: Job) -> Result:
    fmt = job.opt("fmt") or "pdf"
    outputs = []
    if job.opt("layout", "preserve") == "preserve":
        paths = job.files()
        for n, path in enumerate(paths):
            job.checkpoint(n*100/len(paths), path.name)
            outputs.append(convert_office_file(job, path, fmt, job.outdir/(safe_stem(path)+"."+fmt)))
        return Result("已保留版式转换 {} 份文档。".format(len(outputs)), outputs)
    if fmt == "txt":
        return office_to_text(job)
    if fmt == "docx":
        for path in job.files():
            text = office_text_from(path)
            dest = job.outdir / (safe_stem(path) + ".docx")
            _write_docx(dest, text.splitlines())
            outputs.append(dest)
        return Result("已按段落生成 DOCX。当前使用文字提取模式，不保留原始版式。", outputs)
    if fmt == "html":
        for path in job.files():
            text = office_text_from(path)
            dest = job.outdir / (safe_stem(path) + ".html")
            dest.write_text("<meta charset='utf-8'><pre>{}</pre>".format(text.replace("&", "&amp;").replace("<", "&lt;")), encoding="utf-8")
            outputs.append(dest)
        return Result("已生成 HTML 文本。", outputs)
    raise RuntimeError("文字提取模式仅支持 txt、docx、html；其他格式请选择保留版式模式。")


def office_to_image(job: Job) -> Result:
    soffice = _soffice(job)
    if not soffice:
        raise RuntimeError("未检测到可用的文档转换组件，无法将文档转为图片。请安装并配置文档转换组件后重试。")
    dpi = int(job.number("dpi", 150))
    outputs = []
    for path in job.files():
        with tempfile.TemporaryDirectory(prefix="office-images-") as temp:
            pdf = convert_office_file(job, path, "pdf", Path(temp)/(safe_stem(path)+".pdf"))
            target = unique(job.outdir/safe_stem(path))
            target.mkdir()
            outputs.extend(render_pdf(pdf, target, dpi))
    return Result("已导出图片。", outputs)
