"""Make PPT embedded fonts visible only to an isolated Linux conversion."""
import io
import os
import posixpath
import struct
import sys
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from fontTools.ttLib import TTFont, TTLibError
from lxml import etree

from .common import application_root

P = "http://schemas.openxmlformats.org/presentationml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
REL = "http://schemas.openxmlformats.org/package/2006/relationships"


def font_environment(path, workspace):
    """Use a private Fontconfig directory; never install into the user profile."""
    if not sys.platform.startswith("linux") or path.suffix.lower() != ".pptx":
        return {}
    folder = workspace / "embedded-fonts"
    with zipfile.ZipFile(path) as archive:
        presentation = etree.fromstring(archive.read("ppt/presentation.xml"))
        embedded = presentation.find("{"+P+"}embeddedFontLst")
        if embedded is None:
            return {}
        relationships = etree.fromstring(archive.read("ppt/_rels/presentation.xml.rels"))
        targets = {item.get("Id"): item.get("Target") for item in relationships.findall("{"+REL+"}Relationship")
                   if item.get("Type") == R+"/font" and item.get("TargetMode") != "External"}
        parts = set()
        for item in embedded.findall("{"+P+"}embeddedFont"):
            for style in ("regular", "bold", "italic", "boldItalic"):
                node = item.find("{"+P+"}"+style)
                target = targets.get(node.get("{"+R+"}id")) if node is not None else None
                if not target:
                    continue
                part = posixpath.normpath(posixpath.join("ppt", target)) if not target.startswith("/") else target[1:]
                if not part.startswith("ppt/") or part not in archive.namelist():
                    continue
                parts.add(part)
        for part in sorted(parts):
            payload = archive.read(part)
            if len(payload) < 82:
                continue
            total, size, version, flags = struct.unpack_from("<4I", payload)
            # Compressed/encrypted EOT cannot be read by slicing the tail.
            if (total != len(payload) or not 0 < size < total
                    or version not in (0x00010000, 0x00020001, 0x00020002)
                    or flags & (0x4 | 0x10) or struct.unpack_from("<H", payload, 34)[0] != 0x504C):
                continue
            data = payload[-size:]
            try:
                with TTFont(io.BytesIO(data)) as font:
                    permissions = font["OS/2"].fsType
                    if permissions & 0x0202 or permissions & 0x0004 and not permissions & 0x0008:
                        continue
            except (TTLibError, KeyError):
                continue
            folder.mkdir(exist_ok=True)
            (folder / (str(len(list(folder.iterdir())))+".ttf")).write_bytes(data)
    if not folder.is_dir():
        return {}
    bundled = application_root() / "vendor/etc/fonts/fonts.conf"
    configured = Path(os.environ.get("FONTCONFIG_FILE", "/etc/fonts/fonts.conf"))
    base = bundled if bundled.is_file() else configured
    config = workspace / "fonts.conf"
    config.write_text(
        '<?xml version="1.0"?><!DOCTYPE fontconfig SYSTEM "urn:fontconfig:fonts.dtd">'
        '<fontconfig><include ignore_missing="yes">'+escape(str(base))+'</include>'
        '<dir>'+escape(str(folder))+'</dir><cachedir>'+escape(str(workspace/"font-cache"))+
        '</cachedir></fontconfig>', encoding="utf-8")
    return {"FONTCONFIG_FILE": str(config), "FONTCONFIG_PATH": str(workspace)}
