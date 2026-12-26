"""Build an offline, uncompressed CHM and check a candidate's PDF output.

No CHM compiler, browser, external HTML or original application data is used.
The two cases are default settings and chm-toc=1 plus chm-keep-missing=1.
"""
from pathlib import Path
from struct import pack
from uuid import UUID


CHAPTERS = (("起点", "start.htm"), ("缺失章节", "missing.htm"), ("终点", "end.htm"))


def _encint(number):
    """CHM directory integers are written most-significant group first."""
    groups = [number & 127]
    while number > 127:
        number >>= 7
        groups.append(128 | (number & 127))
    return bytes(reversed(groups))


def _contents():
    def html(body):
        return ('<html><head><meta charset="utf-8"></head><body>' +
                body + '</body></html>').encode("utf-8")

    entries = ('<li><object type="text/sitemap"><param name="Name" value="{}">'
               '<param name="Local" value="{}"></object></li>')
    toc = "<ul>" + "".join(entries.format(*row) for row in CHAPTERS) + "</ul>"
    system = pack("<I", 3)
    for tag, name in [(0, b"contents.hhc"), (2, b"start.htm"), (3, b"Candidate")]:
        system += pack("<HH", tag, len(name) + 1) + name + b"\0"
    # The index intentionally reverses filename order, with a missing chapter
    # in the middle. Inserting a contents page shifts both chapter targets.
    storage = "Uncompressed"
    name_list = pack("<HHH", len(storage) + 4, 1, len(storage))
    return {
        "::DataSpace/NameList": name_list + (storage + "\0").encode("utf-16le"),
        "/#SYSTEM": system,
        "/contents.hhc": html(toc),
        "/end.htm": html('<h1>第二章</h1><p id="finish">终点正文</p>'
                         '<a href="start.htm#begin">返回起点</a>'),
        "/start.htm": html('<h1>第一章</h1><p id="begin">起点正文</p>'
                           '<a href="end.htm#finish">前往终点</a>'),
    }


def make_chm(path):
    """Write a deterministic ITSF v3 archive to a new file only."""
    path = Path(path)
    files = _contents()
    data, directory = bytearray(), bytearray()
    for name, content in sorted(files.items()):
        key = name.encode("utf-8")
        directory.extend(_encint(len(key)) + key + _encint(0))
        directory.extend(_encint(len(data)) + _encint(len(content)))
        data.extend(content)

    # Single 4 KiB leaf, all files in uncompressed section 0. Five entries
    # fit one quick-reference group at density 2.
    block = 4096
    unused = block - 20 - len(directory)
    pmgl = pack("<4sIIii", b"PMGL", unused, 0, -1, -1)
    pmgl += directory + bytes(unused - 2) + pack("<H", len(files))
    guid = UUID("5d02926a-212e-11d0-9df9-00a0c922e6ec").bytes_le
    itsp = pack("<4s6I4i2I", b"ITSP", 1, 84, 10, block, 2, 1, -1, 0, 0, -1, 1, 0x804)
    itsp += guid + pack("<Iiii", 84, -1, -1, -1)
    index_size = len(itsp) + len(pmgl)
    data_offset = 96 + 24 + index_size
    itsf = pack("<4s5I", b"ITSF", 3, 96, 1, 0, 0x804)
    itsf += UUID("7c01fd10-7baa-11d0-9e0c-00a0c922e6ec").bytes_le
    itsf += UUID("7c01fd11-7baa-11d0-9e0c-00a0c922e6ec").bytes_le
    itsf += pack("<5Q", 96, 24, 120, index_size, data_offset)
    header = pack("<IIQII", 0x1fe, 0, data_offset + len(data), 0, 0)
    with path.open("xb") as stream:
        stream.write(itsf + header + itsp + pmgl + data)
    return path


def verify_chm(pdf, keep, title=None):
    """Check chapter order, destinations and optionally the blank page and printed index."""
    import fitz

    def check(condition, what):
        if not condition:
            raise AssertionError(f"{pdf} — {what}")

    with fitz.open(pdf) as doc:
        start, end = (1, 3) if keep else (0, 1)
        check(len(doc) == end + 1, f"expected {end + 1} pages, found {len(doc)}")
        toc = [[1, "起点", start + 1], [1, "终点", end + 1]]
        if keep:
            toc.insert(1, [1, "缺失章节", 3])
            rows = doc[0].get_text().splitlines()
            check(rows and rows[0].strip(), "missing contents title")
            if title is not None:
                check(rows[0] == title, f"unexpected title {rows[0]}")
            check(rows[1:] == ["起点", "缺失章节", "终点", "2", "3", "4"], f"contents rows {rows}")
            check([link["page"] for link in doc[0].get_links()] == [1, 2, 3], "contents links")
            blank = doc[2]
            check(not blank.get_text().strip() and not blank.get_links(), "missing chapter contents")
            check(blank.get_pixmap(colorspace=fitz.csGRAY).samples.strip(b"\xff") == b"",
                  "missing chapter was not rendered blank")
        check(doc.get_toc() == toc, f"bookmarks {doc.get_toc()}")
        for current, target, body, anchor in ((start, end, "起点正文", "终点正文"),
                                              (end, start, "终点正文", "起点正文")):
            page = doc[current]
            check(body in page.get_text(), f"missing body {body}")
            matches = doc[target].search_for(anchor)
            check(len(matches) == 1, f"anchor text {anchor}")
            links = page.get_links()
            check(links, f"missing cross-chapter link on page {current + 1}")
            # MuPDF may emit one annotation per Chinese character.
            for link in links:
                check(link["kind"] == fitz.LINK_GOTO and link["page"] == target, f"wrong target {link}")
                check(abs(link["to"].y - matches[0].y0) < 10, f"wrong anchor {link}")
        return {"pages": len(doc), "bookmarks": doc.get_toc(), "links": sum(len(p.get_links()) for p in doc)}


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--make", type=Path, metavar="NEW_CHM")
    mode.add_argument("--verify", type=Path, metavar="PDF")
    parser.add_argument("--keep", action="store_true", help="expect a printed index and a missing chapter")
    parser.add_argument("--title", help="check the exact contents title")
    args = parser.parse_args()
    print(make_chm(args.make) if args.make else verify_chm(args.verify, args.keep, args.title))
