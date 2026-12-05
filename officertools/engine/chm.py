"""Render extracted CHM chapters with local images, tables and bookmarks."""
import io
import re
import os
import sys
import tempfile
import uuid
from html import escape
from html.parser import HTMLParser
from urllib.parse import unquote, urlsplit
from pathlib import Path

import fitz
from lxml import html as html_parser, etree
from .common import find_tool, run_cmd


def decode_html(path):
    data = path.read_bytes()
    declared = re.search(br'charset\s*=\s*["\']?\s*([\w-]+)', data[:8192], re.I)
    encodings = ([declared[1].decode("ascii")] if declared else []) + ["utf-8-sig", "gb18030", "cp1252"]
    for encoding in encodings:
        try:
            return data.decode(encoding)
        except (UnicodeError, LookupError):
            pass
    return data.decode("utf-8", errors="replace")


class Contents(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.items, self.item, self.depth = [], {}, 0

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "ul":
            self.depth += 1
        elif tag == "object":
            self.item = {}
        elif tag == "param":
            self.item[attrs.get("name", "").lower()] = attrs.get("value", "")

    def handle_endtag(self, tag):
        if tag == "ul":
            self.depth = max(0, self.depth-1)
        elif tag == "object" and self.item.get("local"):
            self.items.append((max(1, self.depth), self.item.get("name", ""), self.item["local"]))


def chapters(root):
    files = {path.relative_to(root).as_posix().casefold(): path for path in root.rglob("*") if path.is_file()}
    ordered, seen = [], set()
    for toc in sorted(root.rglob("*")):
        if toc.suffix.lower() != ".hhc":
            continue
        parser = Contents()
        parser.feed(decode_html(toc))
        for level, title, local in parser.items:
            parsed = urlsplit(local.replace("\\", "/"))
            if parsed.scheme or parsed.netloc:
                continue
            relative = (toc.parent/unquote(parsed.path)).resolve()
            try:
                key = relative.relative_to(root.resolve()).as_posix().casefold()
            except ValueError:
                continue
            path = files.get(key)
            if path and path not in seen:
                ordered.append((level, title or path.stem, path))
                seen.add(path)
    for key, path in sorted(files.items()):
        if path.suffix.lower() in (".html", ".htm", ".txt") and path not in seen:
            ordered.append((1, path.stem, path))
    return ordered


def browser_executable(job=None):
    if job and job.opt("browser-path"):
        return str(job.file("browser-path"))
    found = find_tool(["chromium", "chromium-browser", "google-chrome", "chrome", "msedge"])
    candidates = [found, "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                  "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"]
    if sys.platform == "win32":
        for variable in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            for app in ("Google/Chrome/Application/chrome.exe", "Microsoft/Edge/Application/msedge.exe"):
                candidates.append(str(Path(os.environ.get(variable, ""))/app))
    return next((str(p) for p in candidates if p and Path(p).is_file()), None)


def local_target(root, source, href):
    url = urlsplit(href.replace("\\", "/"))
    if url.scheme and url.scheme != "file" or url.netloc:
        return None
    path = Path(unquote(url.path)) if url.scheme == "file" else source.parent/unquote(url.path)
    if not url.path:
        path = source
    try:
        key = path.resolve().relative_to(root.resolve()).as_posix().casefold()
    except ValueError:
        return None
    return key, unquote(url.fragment)


def prepared_html(root, path):
    text = decode_html(path)
    if path.suffix.lower() == ".txt":
        text = "<pre>"+escape(text)+"</pre>"
    tree = html_parser.document_fromstring(text)
    # Decode once, then normalize encodings and legacy named anchors.
    for element in tree.xpath("//meta"):
        if element.get("charset") or element.get("http-equiv", "").lower() == "content-type":
            element.getparent().remove(element)
    head = tree.find("head")
    if head is None:
        head = html_parser.Element("head"); tree.insert(0, head)
    head.insert(0, html_parser.Element("meta", charset="utf-8"))
    for element in tree.xpath("//a[@name]"):
        if not element.get("id"):
            element.set("id", element.get("name"))
    files = {p.relative_to(root).as_posix().casefold(): p for p in root.rglob("*") if p.is_file()}
    for element in tree.xpath("//*[@src or @href]"):
        for attr in ("src", "href"):
            value = element.get(attr)
            if not value:
                continue
            target = local_target(root, path, value)
            if target and target[0] in files and not value.startswith("#"):
                from urllib.parse import quote
                relative = os.path.relpath(files[target[0]], path.parent).replace(os.sep, "/")
                element.set(attr, quote(relative) + ("#"+quote(target[1]) if target[1] else ""))
    return tree


def browser_chapter(job, root, path, tree, anchors, work, index):
    executable = browser_executable(job)
    if not executable:
        raise RuntimeError("Chromium 渲染需要 Chrome、Edge 或 Chromium；请安装后填写浏览器程序路径。")
    marker = "OfficeToolsAnchorProbe"+uuid.uuid4().hex
    body = tree.find("body")
    if not job.flag("chm-scripts"):
        policy = etree.Element("meta", attrib={"http-equiv": "Content-Security-Policy",
                                               "content": "script-src 'none'; object-src 'none'"})
        tree.find("head").insert(0, policy)
    probe = etree.SubElement(body, "div", style="break-before:page;page-break-before:always;font:10pt sans-serif")
    etree.SubElement(probe, "p").text = marker
    for anchor in sorted(anchors):
        from urllib.parse import quote
        etree.SubElement(probe, "a", href="#"+quote(anchor)).text = anchor+" "
    # Keep the chapter's URL and relative-resource base intact.
    original = path.read_bytes()
    render_path = path if path.suffix.lower() != ".txt" else path.with_name(".officertools-"+uuid.uuid4().hex+".html")
    dest = work/("chapter-{}.pdf".format(index))
    try:
        render_path.write_bytes(html_parser.tostring(tree, encoding="utf-8", method="html", doctype="<!doctype html>"))
        args = [executable, "--headless", "--no-first-run", "--no-default-browser-check",
                "--no-pdf-header-footer", "--disable-background-networking",
                "--user-data-dir="+str(work/"profile"), "--print-to-pdf="+str(dest),
                "--timeout=60000", "--virtual-time-budget="+str(max(1, round(job.number("script-wait", 1)*1000)))]
        log = run_cmd(args+[render_path.resolve().as_uri()])
        if not dest.is_file():
            raise RuntimeError("浏览器未生成章节 PDF：" + path.name + "\n" + log[-2000:])
    finally:
        if render_path == path:
            path.write_bytes(original)
        else:
            render_path.unlink(missing_ok=True)
    document = fitz.open(dest)
    names = document.resolve_names()
    probe_page = next((p.number for p in document if marker in p.get_text().replace("\n", "")), None)
    if probe_page is None:
        document.close()
        raise RuntimeError("浏览器渲染未保留章节边界，请检查该章节脚本或选择内置渲染：" + path.name)
    if probe_page == 0:
        document.close()
        raise RuntimeError("章节没有可打印正文：" + path.name)
    positions = {}
    for name, target in names.items():
        if 0 <= target["page"] < probe_page and "to" in target:
            positions[unquote(name)] = (target["page"], fitz.Point(target["to"])*document[target["page"]].transformation_matrix)
    links = []
    for page in document:
        if page.number >= probe_page:
            break
        for link in page.get_links():
            if link.get("nameddest") in positions:
                number, point = positions[link["nameddest"]]
                links.append((page.number, link["from"], ("internal", number, point)))
            elif "uri" in link or "file" in link:
                links.append((page.number, link["from"], link.get("uri") or link["file"]))
            elif link["kind"] == fitz.LINK_GOTO:
                links.append((page.number, link["from"], ("internal", link["page"], link["to"])))
    document.delete_pages(probe_page, len(document)-1)
    return document, positions, links


def chapters_to_pdf(job, root, destination):
    root = Path(root).resolve()
    items = chapters(root)
    if not items:
        raise RuntimeError("CHM 中没有可转换的 HTML 正文。")
    renderer = job.opt("chm-renderer", "builtin")
    if renderer not in ("builtin", "chromium"):
        raise ValueError("请选择有效的 CHM 渲染方式。")
    wait = job.number("script-wait", 1)
    if not 0 <= wait <= 30:
        raise ValueError("脚本等待时长须为 0～30 秒。")
    trees = {path: prepared_html(root, path) for _, _, path in items}
    wanted = {}
    for path, tree in trees.items():
        key = path.relative_to(root).as_posix().casefold()
        wanted.setdefault(key, set()).update(tree.xpath("//*[@id]/@id"))
        for href in tree.xpath("//a/@href"):
            target = local_target(root, path, href)
            if target and target[1]:
                wanted.setdefault(target[0], set()).add(target[1])
    targets, pending, unresolved = {}, [], []
    with fitz.open() as output, tempfile.TemporaryDirectory(prefix="chm-render-") as work:
        toc, previous_level = [], 0
        for index, (level, title, path) in enumerate(items):
            job.checkpoint(index*100/len(items), "转换章节："+title)
            key = path.relative_to(root).as_posix().casefold()
            tree = trees[path]
            text = html_parser.tostring(tree, encoding="unicode", method="html")
            if renderer == "chromium":
                chapter, positions, links = browser_chapter(job, root, path, tree, wanted.get(key, set()), Path(work), index)
                offset = len(output)
                targets[key, ""] = (offset, fitz.Point(0, 0))
                for name, (number, point) in positions.items():
                    targets[key, name] = (offset+number, point)
                for number, box, href in links:
                    if isinstance(href, tuple):
                        href = ("internal", offset+href[1], href[2])
                    pending.append((offset+number, box, path, href))
                level = min(level, previous_level+1)
                toc.append([level, title, offset+1]); previous_level = level
                output.insert_pdf(chapter, links=False)
                chapter.close()
                continue
            stream = io.BytesIO()
            writer = fitz.DocumentWriter(stream)
            archive = fitz.Archive(str(path.parent))
            # Linked local stylesheets are read explicitly; scripts never execute.
            styles = []
            class Styles(HTMLParser):
                def handle_starttag(self, tag, attrs):
                    attrs = dict(attrs)
                    if tag != "link" or attrs.get("rel", "").lower() != "stylesheet":
                        return
                    url = urlsplit(attrs.get("href", ""))
                    if url.scheme or url.netloc:
                        return
                    css = (path.parent/unquote(url.path)).resolve()
                    try:
                        css.relative_to(root.resolve())
                    except ValueError:
                        return
                    if css.is_file():
                        styles.append(decode_html(css))
            Styles().feed(text)
            css = "\n".join(styles)+"\nbody{font-size:11pt}img{max-width:100%}pre{white-space:pre-wrap}table{border-collapse:collapse}"
            story = fitz.Story(html=text, user_css=css, archive=archive)
            positions = []
            def rectfn(rect_num, filled):
                job.checkpoint()
                return fitz.Rect(0, 0, 595, 842), fitz.Rect(36, 36, 559, 806), None
            try:
                story.write(writer, rectfn, positionfn=positions.append)
            finally:
                writer.close()
            with fitz.open(stream=stream.getvalue(), filetype="pdf") as chapter:
                if len(chapter):
                    level = min(level, previous_level+1)
                    toc.append([level, title, len(output)+1])
                    previous_level = level
                    offset = len(output)
                    targets[key, ""] = (offset, fitz.Point(36, 36))
                    for position in positions:
                        if not position.open_close & 1:
                            continue
                        if position.id:
                            targets.setdefault((key, position.id), (offset+position.page_num-1, fitz.Rect(position.rect).tl))
                        if position.href:
                            pending.append((offset+position.page_num-1, fitz.Rect(position.rect), path, position.href))
                    output.insert_pdf(chapter, links=False)
        if not len(output):
            raise RuntimeError("CHM 没有生成任何 PDF 页面。")
        output.set_toc(toc)
        for number, box, source, href in pending:
            if isinstance(href, tuple):
                target = (href[1], href[2])
            else:
                local = local_target(root, source, href)
                target = targets.get(local) if local else None
                if local and target is None:
                    unresolved.append(source.name+": "+href)
                    continue
                if not local:
                    if urlsplit(href).scheme in ("http", "https", "mailto"):
                        output[number].insert_link({"kind": fitz.LINK_URI, "from": box, "uri": href})
                    continue
            output[number].insert_link({"kind": fitz.LINK_GOTO, "from": box, "page": target[0], "to": target[1]})
        output.save(destination, garbage=4, deflate=True)
    return {"renderer": renderer, "unresolved": unresolved,
            "script_chapters": sum(bool(tree.xpath("//script")) for tree in trees.values())}
