"""Run synthetic panel and shared-Form fixtures through the Windows launchers."""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile

import fitz
from PIL import Image, ImageDraw

from .candidate_dicom import _execute
from .verify_vertical_scans import digest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("--previous", type=Path,
                        help="Optional 8e99a26 Windows build. Close its expected Form rejection dialog.")
    args = parser.parse_args()
    if not __debug__ or sys.platform != "win32":
        parser.error("Use Windows Python without -O.")
    packages = {"current": args.package.resolve(strict=True)}
    if args.previous:
        packages["previous"] = args.previous.resolve(strict=True)
    if any(args.evidence.resolve().is_relative_to(p) for p in packages.values()):
        parser.error("Keep the evidence outside both packages.")
    args.evidence.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="panels-", dir=args.evidence.resolve()))
    print(work, flush=True)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
    from test_scan_panels import spread
    from test_scan_form_repair import nested_scan

    page = spread()
    spotted = spread()
    ImageDraw.Draw(spotted).rectangle((663, 807, 666, 810), fill=0)
    scan = work/"双栏.tiff"
    page.save(scan, save_all=True, append_images=[spread(4, 4), spotted, page])
    source = work/"图层.pdf"
    nested_scan(source, "hidden")
    inputs = {p.name: digest(p) for p in (scan, source)}
    report = {"inputs": inputs}
    env = {k: v for k, v in os.environ.items() if k.upper() not in
           {"PYTHONPATH", "PYTHONHOME", "TCLLIBPATH", "TESSDATA_PREFIX", "OFFICERTOOLS_OCR_STAGE"}}
    env.update(PATH=str(Path(os.environ["SystemRoot"])/"System32"), TEMP=str(work), TMP=str(work),
               HOME=str(work), APPDATA=str(work/"profile"), LOCALAPPDATA=str(work/"local"))
    for label, root in packages.items():
        binaries = ("办公工具箱.exe", "tools/PDF/PDF纠偏.exe", "tools/PDF/PDF图片水印移除.exe",
                    "vendor/Library/bin/ffmpeg.exe")
        manifest = json.loads((root/"SHA256SUMS.json").read_bytes())
        hashes = {p: digest(root/p) for p in binaries}
        assert all(manifest[p] == h for p, h in hashes.items())
        data = report[label] = {"binaries": hashes}
        out = work/label
        log = _execute([str(root/binaries[1]), "--run", "file="+str(scan),
                        "deskew-method=mixed-projection", "page-skew=4:2",
                        "--out="+str(out)], work, label+"-angles", env)
        assert "逐页指定纠偏 2.0" in log
        with Image.open(next(out.glob("*.tiff"))) as result:
            assert result.n_frames == 4
            if label == "previous":
                assert "-4.0°" in log and "4.5°" in log and result.size != page.size
            else:
                assert log.count("分区角度冲突") == 2 and "估角 4.0°" in log
                for index, expected in ((0, page), (2, spotted)):
                    result.seek(index)
                    assert result.size == expected.size
                    assert result.convert("L").tobytes() == expected.tobytes()
            result.seek(3)
            assert result.width > page.width
        data["angles"] = [line for line in log.splitlines() if "第 " in line]

        command = [str(root/binaries[2]), "--run", "file="+str(source), "match=scan-repair",
                   "repair-rect=1,1,199,147", "repair-color=red", "ranges=1", "--out="+str(out)]
        if label == "previous":
            try:
                _execute(command, work, label+"-preview", env)
            except RuntimeError:
                assert "独立扫描底图" in (work/(label+"-preview.log")).read_text("utf8")
            else:
                raise AssertionError("Expected the old nested-image rejection")
            assert not list(out.glob("*.pdf"))
            data["nested_rejected"] = True
        else:
            _execute(command, work, label+"-preview", env)
            assert not list(out.glob("*.pdf"))
            with Image.open(next(out.glob("*_repair_mask_*.png"))) as mask:
                assert mask.histogram()[255] == 88 and mask.getbbox() == (60, 52, 71, 60)
            _execute([*command, "preview=0"], work, label+"-repair", env)
            with fitz.open(source) as a, fitz.open(next(out.glob("*.pdf"))) as b:
                assert len(b.get_ocgs()) == len(a.get_ocgs()) == 1
                assert b.get_toc() == a.get_toc() == [[1, "Second", 2]]
                assert a[1].get_pixmap().samples == b[1].get_pixmap().samples
                assert [p.get_text() for p in a] == [p.get_text() for p in b]
                assert "Invisible" not in b[1].get_text()
                patched = Image.frombytes("RGB", (201, 149), b[0].get_pixmap().samples)
                assert min(patched.getpixel((65, 56))) > 230
                patched.paste("red", (60, 52, 71, 60))
                assert patched.tobytes() == a[0].get_pixmap().samples
            data.update(repaired_pixels=88, other_page_unchanged=True, hidden_layer_retained=True)
            blocked = work/"局部剪裁.pdf"
            nested_scan(blocked, "clip")
            before = digest(blocked)
            rejected = work/"rejected"
            try:
                _execute([str(root/binaries[2]), "--run", "file="+str(blocked), "match=scan-repair",
                          "repair-rect=1,1,199,147", "repair-color=red", "ranges=1", "preview=0",
                          "--out="+str(rejected)], work, "clipped", env)
            except RuntimeError as error:
                assert str(error).startswith("clipped exit 1,")
                refusal = (work/"clipped.log").read_text("utf8")
                assert "处理失败" in refusal and "裁剪" in refusal and "Traceback" not in refusal
            else:
                raise AssertionError("A clipped scan cannot safely be repaired")
            assert digest(blocked) == before and not list(rejected.glob("*.pdf"))
            data["clipped_input_exit"] = 1
        assert inputs == {p.name: digest(p) for p in (scan, source)}
        print(label, "PASS", flush=True)
    (work/"verified.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), "utf8")


if __name__ == "__main__":
    main()
