"""Exercise page-local repair and catalog preservation in frozen Windows launchers."""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile

import fitz
from PIL import Image

from .candidate_dicom import _execute
from .verify_vertical_scans import digest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--previous", type=Path, help="Optional c3d9ec8 reference build")
    args = parser.parse_args()
    if not __debug__ or sys.platform != "win32":
        parser.error("Use Windows Python without -O.")
    builds = {"current": args.package.resolve(strict=True)}
    if args.previous:
        builds["previous"] = args.previous.resolve(strict=True)
    if any(args.evidence.resolve().is_relative_to(p) for p in builds.values()):
        parser.error("Keep the evidence outside the packages.")
    args.evidence.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="repair-", dir=args.evidence.resolve()))
    print(work, flush=True)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
    from test_watermark_pages import BOXES, make_document, selection, verify_preserved, verify_repair

    source = work/"旋转与隐藏图层.pdf"
    make_document(source, forms=True)
    report = {"input": digest(source)}
    env = {k: v for k, v in os.environ.items() if k.upper() not in
           {"PYTHONPATH", "PYTHONHOME", "TCLLIBPATH", "TESSDATA_PREFIX", "OFFICERTOOLS_OCR_STAGE"}}
    env.update(PATH=str(Path(os.environ["SystemRoot"])/"System32"), TEMP=str(work), TMP=str(work),
               HOME=str(work), APPDATA=str(work/"profile"), LOCALAPPDATA=str(work/"local"))
    tool = "tools/PDF/PDF图片水印移除.exe"
    for name, root in builds.items():
        manifest = json.loads((root/"SHA256SUMS.json").read_bytes())
        hashes = {p: digest(root/p) for p in ("办公工具箱.exe", tool, "vendor/Library/bin/ffmpeg.exe")}
        assert all(manifest[p] == h for p, h in hashes.items())
        row = report[name] = {"binaries": hashes}
        command = [str(root/tool), "--run", f"file={source}"]
        out = work/name
        log = _execute([*command, "match=stream-md5", f"sample-pdf={source}", "sample-index=1",
                        "preview=0", "ranges=1", f"--out={out}"], work, name, env)
        assert "已移除 1 个" in log
        exported, = out.glob("*.pdf")
        with fitz.open(source) as a, fitz.open(exported) as b:
            assert b[0].get_pixmap().pixel(35, 24) == (255, 255, 255)
            assert all(a[i].get_pixmap().samples == b[i].get_pixmap().samples for i in (1, 2, 3))
            diff = sum(x != y for x, y in zip(a[4].get_pixmap().samples, b[4].get_pixmap().samples, strict=True))
            row.update(bookmarks=len(b.get_toc()), layers=len(b.get_ocgs()), changed_channels=diff)
            if name == "previous":
                assert not b.get_toc() and not b.get_ocgs() and "Hidden text" in b[4].get_text() and diff > 0
            else:
                verify_preserved(a, b)
                assert diff == 0
        assert digest(source) == report["input"]
        print(name, "catalog PASS", flush=True)

    repair = [str(builds["current"]/tool), "--run", f"file={source}", "match=scan-repair", "repair-color=red"]
    boxes = "repair-rect=" + selection((2, 4))
    out = work/"preview"
    _execute([*repair, boxes, f"--out={out}"], work, "preview", env)
    assert len(list(out.glob("*.png"))) == 4 and not list(out.glob("*.pdf"))
    for n in (2, 4):
        x, y, w, h = BOXES[n]
        assert (out/f"{source.stem}_repair_preview_{n}.png").is_file()
        with Image.open(out/f"{source.stem}_repair_mask_{n}.png") as mask:
            assert mask.size == (160, 240) and mask.getbbox() == (x, y, x+w, y+h)
            assert mask.histogram()[255] == w*h == 180
    out = work/"export"
    _execute([*repair, boxes, "preview=0", f"--out={out}"], work, "export", env)
    fixed, = out.glob("*.pdf")
    with fitz.open(source) as a, fitz.open(fixed) as b:
        verify_repair(a, b, {2, 4})
    invalid = work/"invalid"
    try:
        _execute([*repair, "repair-rect=1:30,20,12,8;2:170,120,18,10", "preview=0",
                  f"--out={invalid}"], work, "invalid", env)
    except RuntimeError as exc:
        assert str(exc).startswith("invalid exit 1,")
        log = (work/"invalid.log").read_text("utf8")
        assert "第 2 页" in log and "超出" in log and "Traceback" not in log
    else:
        raise AssertionError("Out-of-bounds repair was accepted")
    assert not list(invalid.glob("*.pdf")) and digest(source) == report["input"]
    report.update(repaired=[2, 4], pixels_per_mask=180, output=digest(fixed), invalid_exit=1)
    (work/"verified.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf8")
    print("page selection PASS")


if __name__ == "__main__":
    main()
