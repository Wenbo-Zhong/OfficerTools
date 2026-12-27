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


def _archive_path(root, source, url_path):
    """A leading slash refers to the CHM root, never the drive root."""
    path = unquote(url_path).replace("\\", "/")
    if path.startswith("//") or re.match(r"^/?[a-zA-Z]:", path):
        return None
    return root/path[1:] if path.startswith("/") else source.parent/path


def chapters(root, missing=None, keep_missing=False, topics=None):
    files = {path.relative_to(root).as_posix().casefold(): path for path in root.rglob("*") if path.is_file()}
    ordered, seen, seen_topics = [], {}, set()

    def add(key, level, title, path, fragment=""):
        # Several table-of-contents entries may share a single HTML file.
        # Render it once but retain the distinct destinations in HHC order.
        if key not in seen:
            seen[key] = len(ordered)
            ordered.append((level, title, path))
        if topics is not None and (key, fragment) not in seen_topics:
            topics.append((level, title, seen[key], fragment))
            seen_topics.add((key, fragment))

    for toc in sorted(root.rglob("*")):
        if toc.suffix.lower() != ".hhc":
            continue
        parser = Contents()
        parser.feed(decode_html(toc))
        for level, title, local in parser.items:
            parsed = urlsplit(local.replace("\\", "/"))
            if parsed.scheme or parsed.netloc:
                continue
            relative = _archive_path(root, toc, parsed.path)
            if relative is None:
                continue
            try:
                key = relative.resolve().relative_to(root.resolve()).as_posix().casefold()
            except ValueError:
                continue
            path = files.get(key)
            if not path and key not in seen and relative.suffix.lower() in (".htm", ".html", ".txt"):
                if missing is not None:
                    missing.append(local)
                if keep_missing:
                    add(key, level, title or relative.stem, None)
                else:
                    seen[key] = None
            elif path:
                add(key, level, title or path.stem, path, unquote(parsed.fragment))
    for key, path in sorted(files.items()):
        if path.suffix.lower() in (".html", ".htm", ".txt") and key not in seen:
            add(key, 1, path.stem, path)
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
    href = href.replace("\\", "/")
    # Chromium PDF annotations on Windows can be decoded by MuPDF as
    # /D:/folder/file.htm#id or D:/folder/file.htm#id, without a URI scheme.
    if sys.platform == "win32" and re.match(r"^/?[a-zA-Z]:/", href):
        href = "file:///" + href.lstrip("/")
    url = urlsplit(href)
    if url.scheme and url.scheme != "file" or url.netloc:
        return None
    if url.scheme == "file":
        from urllib.request import url2pathname
        path = Path(url2pathname(url.path))
    elif url.path.startswith("/") and Path(unquote(url.path)).is_relative_to(root):
        # Like Windows drive names above, MuPDF can return an already
        # resolved file annotation without a URI scheme on POSIX.
        path = Path(unquote(url.path))
    else:
        path = _archive_path(root, source, url.path)
        if path is None:
            return None
    if not url.path:
        path = source
    try:
        key = path.resolve().relative_to(root.resolve()).as_posix().casefold()
    except ValueError:
        return None
    return key, unquote(url.fragment)


def prepared_html(root, path, files=None):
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
    if files is None:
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


def _builtin_html(root, path, tree, files, styles):
    """Resolve linked styles once, including older Word-generated CHM styles."""
    # Story treats these HTML5 elements as inline content and ignores
    # hidden, which can move nested summaries ahead of the preceding answer.
    for node in tree.xpath("//details[ancestor-or-self::*[@hidden]] | //details//*[@hidden]"):
        node.drop_tree()
    for node in tree.xpath("//details"):
        node.set("open", "")
    for link in tree.xpath("//link[@href]"):
        if "stylesheet" not in link.get("rel", "").lower().split():
            continue
        target = local_target(root, path, link.get("href"))
        css = files.get(target[0]) if target else None
        if not css:
            link.drop_tree()
            continue
        if css not in styles:
            styles[css] = decode_html(css)
        link.tag = "style"
        link.attrib.clear()
        link.text = styles[css]
    # Named @page and MS Office @list blocks interrupt Story's CSS parser.
    # The document writer already supplies physical page dimensions.
    for element in tree.xpath("//style"):
        if element.text and "mso-" in element.text.lower():
            element.text = re.sub(r"(?im)^[ \t]*@(?:page|list)\s+[\w:.-]+\s*\{[^{}]*\}",
                                  "", element.text)
    return html_parser.tostring(tree, encoding="unicode", method="html")


def browser_chapter(job, root, path, tree, anchors, work, index):
    executable = browser_executable(job)
    if not executable:
        raise RuntimeError("Chromium 渲染需要 Chrome、Edge 或 Chromium；请安装后填写浏览器程序路径。")
    # Some Edge fonts map the "ffi" in a textual probe to an ambiguous
    # ligature in the PDF text layer. A decimal nonce survives extraction.
    marker = str(uuid.uuid4().int)
    body = tree.find("body")
    if body is None:
        raise RuntimeError("章节没有可打印正文：" + path.name)
    scripts = job.flag("chm-scripts")
    script_sources = "'unsafe-inline' file:" if scripts else "'none'"
    # Permit local document resources, not online subresources, plugins or
    # frames. A link to a website can still become an inert PDF annotation.
    policy = etree.Element("meta", attrib={
        "http-equiv": "Content-Security-Policy",
        "content": ("default-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'; "
                    "style-src 'unsafe-inline' file:; img-src file: data:; font-src file: data:; "
                    "script-src " + script_sources)})
    tree.find("head").insert(0, policy)
    for meta in tree.xpath("//meta[@http-equiv]"):
        if meta.get("http-equiv").strip().lower() == "refresh":
            meta.drop_tree()
    if not scripts:
        # CSP blocks execution but Chromium still considers scripting enabled
        # for <noscript>. Explicitly expose the chapter's fallback content.
        for fallback in body.xpath(".//noscript"):
            fallback.drop_tag()
        # A PDF has no disclosure controls. Expand answers for printing,
        # including nested ones. A shared name permits just one open answer.
        for node in body.xpath(".//details[not(ancestor-or-self::*[@hidden])]"):
            node.attrib.pop("name", None)
            node.set("open", "")
    probe = etree.SubElement(body, "div", style="break-before:page;page-break-before:always;font:10pt sans-serif")
    etree.SubElement(probe, "p").text = marker
    for anchor in sorted(anchors):
        from urllib.parse import quote
        etree.SubElement(probe, "a", href="#"+quote(anchor)).text = anchor+" "
    if scripts:
        # Late body.append() used to land on the discarded probe page.
        # Hold the boundary outside the live DOM until printing so replacing
        # body.innerHTML cannot remove it either. No change to the wait limit.
        etree.SubElement(body, "script").text = (
            "(()=>{const boundary=document.currentScript.previousElementSibling;"
            "boundary.remove();window.addEventListener('beforeprint',()=>{"
            # Preserve the initial open states for the chapter's own scripts
            # and include late, locally generated questions at print time.
            "for(const d of document.querySelectorAll('details')){"
            "if(!d.closest('[hidden]')){d.removeAttribute('name');d.open=true;}}"
            "document.body.appendChild(boundary);});})();")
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
    probe_page = next((p.number for p in document if marker in "".join(p.get_text().split())), None)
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


def _prepend_contents(job, output, toc):
    """Lay out titles first, then add final PDF page numbers and clickable rows."""
    title = job.opt("chm-toc-title") or "目录"
    rows = ["<h1>" + escape(title) + "</h1>"]
    for index, (level, text, _, _) in enumerate(toc):
        indent = 16 * min(level - 1, 12)
        rows.append('<p id="row{}" style="margin-left:{}pt">{}</p>'.format(
            index, indent, escape(text)))
    story = fitz.Story(html="".join(rows), user_css=(
        "body{font:12pt sans-serif;color:#243249}h1{font-size:20pt;color:#164976}"
        "p{line-height:1.4;margin:9pt 0;page-break-inside:avoid}"))
    positions = []
    stream = io.BytesIO()
    writer = fitz.DocumentWriter(stream)

    def rectfn(_index, _filled):
        job.checkpoint()
        return fitz.Rect(0, 0, 595, 842), fitz.Rect(36, 36, 500, 806), None

    try:
        story.write(writer, rectfn, positionfn=positions.append)
    finally:
        writer.close()
    with fitz.open(stream=stream.getvalue(), filetype="pdf") as index_doc:
        offset = len(index_doc)
        output.insert_pdf(index_doc, start_at=0, links=False)
    for pos in positions:
        if not pos.id or not pos.open_close & 1:
            continue
        job.checkpoint()
        page = output[pos.page_num-1]
        _, _, start, point = toc[int(pos.id[3:])]
        target = start + offset
        box = fitz.Rect(pos.rect)
        box.x1 = 547
        number = str(target)
        x = box.x1 - fitz.get_text_length(number, fontsize=11)
        page.insert_text((x, box.y0+12), number, fontsize=11, color=(.09, .29, .46))
        page.insert_link({"kind": fitz.LINK_GOTO, "from": box, "page": target-1, "to": point})
    return offset


def chapters_to_pdf(job, root, destination):
    root = Path(root).resolve()
    missing, topics = [], []
    items = chapters(root, missing, job.flag("chm-keep-missing"), topics)
    if not any(path for _, _, path in items):
        raise RuntimeError("CHM 中没有可转换的 HTML 正文。")
    renderer = job.opt("chm-renderer", "builtin")
    if renderer not in ("builtin", "chromium"):
        raise ValueError("请选择有效的 CHM 渲染方式。")
    wait = job.number("script-wait", 1)
    if not 0 <= wait <= 30:
        raise ValueError("脚本等待时长须为 0～30 秒。")
    files = {p.relative_to(root).as_posix().casefold(): p for p in root.rglob("*") if p.is_file()}
    trees = {path: prepared_html(root, path, files) for _, _, path in items if path is not None}
    script_chapters = sum(bool(tree.xpath("//script")) for tree in trees.values())
    wanted = {}
    for _, _, index, fragment in topics:
        path = items[index][2]
        if path and fragment:
            key = path.relative_to(root).as_posix().casefold()
            wanted.setdefault(key, set()).add(fragment)
    for path, tree in trees.items():
        key = path.relative_to(root).as_posix().casefold()
        wanted.setdefault(key, set()).update(tree.xpath("//*[@id]/@id"))
        for href in tree.xpath("//a/@href"):
            target = local_target(root, path, href)
            if target and target[1]:
                wanted.setdefault(target[0], set()).add(target[1])
    targets, pending, unresolved, styles = {}, [], [], {}
    with fitz.open() as output, tempfile.TemporaryDirectory(prefix="chm-render-") as work:
        starts = {}
        for index, (_, title, path) in enumerate(items):
            job.checkpoint(index*100/len(items), "转换章节："+title)
            if path is None:
                output.new_page(width=595, height=842)
                starts[index] = (None, len(output)-1)
                continue
            key = path.relative_to(root).as_posix().casefold()
            tree = trees[path]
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
                starts[index] = (key, offset)
                output.insert_pdf(chapter, links=False)
                chapter.close()
                continue
            stream = io.BytesIO()
            writer = fitz.DocumentWriter(stream)
            archive = fitz.Archive(str(path.parent))
            text = _builtin_html(root, path, tree, files, styles)
            css = ("body{font-size:11pt}img{max-width:100%}pre{white-space:pre-wrap}"
                   "table{border-collapse:collapse}details,summary{display:block}")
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
                    offset = len(output)
                    starts[index] = (key, offset)
                    targets[key, ""] = (offset, fitz.Point(36, 36))
                    for position in positions:
                        if not position.open_close & 1:
                            continue
                        if position.id:
                            targets.setdefault((key, position.id), (offset+position.page_num-1, fitz.Rect(position.rect).tl))
                        if position.href and not fitz.Rect(position.rect).is_empty:
                            pending.append((offset+position.page_num-1, fitz.Rect(position.rect), path, position.href))
                    output.insert_pdf(chapter, links=False)
        if not len(output):
            raise RuntimeError("CHM 没有生成任何 PDF 页面。")
        toc, previous_level, missing_anchors = [], 0, []
        for level, title, index, fragment in topics:
            if index not in starts:
                continue
            key, number = starts[index]
            point = fitz.Point(0, 0)
            if fragment and key:
                if (key, fragment) in targets:
                    number, point = targets[key, fragment]
                else:
                    missing_anchors.append(key+"#"+fragment)
            previous_level = min(level, previous_level+1)
            toc.append((previous_level, title, number+1, point))
        front = _prepend_contents(job, output, toc) if job.flag("chm-toc") else 0
        output.set_toc([[level, title, start + front, {"kind": fitz.LINK_GOTO, "to": point}]
                        for level, title, start, point in toc])
        for number, box, source, href in pending:
            number += front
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
            output[number].insert_link({"kind": fitz.LINK_GOTO, "from": box, "page": target[0]+front, "to": target[1]})
        output.save(destination, garbage=4, deflate=True)
    return {"renderer": renderer, "unresolved": unresolved, "missing": missing, "toc_pages": front,
            "missing_anchors": missing_anchors, "script_chapters": script_chapters}
