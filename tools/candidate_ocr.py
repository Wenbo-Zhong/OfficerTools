"""Replay public OCR transcripts through the frozen Windows image launcher.

Run with python -m tools.candidate_ocr --root <OfficerTools> --evidence <fresh directory>.
The Qwen reply is fixed. This measures the real image, layout and PDF pipeline, not
model quality. Python, PyInstaller, Pillow and PyMuPDF are needed on the test host.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import fitz
from PIL import Image, ImageDraw, ImageFont, ImageOps

from officertools.engine.process_control import controller_class

SOURCE = Path(__file__).resolve().parents[1]
LAUNCHER = "tools/识别/图片OCR.exe"
MAIN = "办公工具箱.exe"
TESS = "vendor/tesseract"
MIXED = "办公工具箱 OfficeBox\n中文英文混排 2026\n金额 Total 123.50"

# This is an independent test executable. It runs in the job's disposable
# tree and accepts one authenticated, matching image without logging headers.
RESPONDER = r'''
import base64, hashlib, hmac, json, os, sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

def arg(key):
    return sys.argv[sys.argv.index(key)+1]

if arg("--host") != "127.0.0.1" or "--offline" not in sys.argv:
    sys.exit(2)
work = Path(os.environ["OT_OCR_REPLAY"])
spec = json.loads((work/"replay.json").read_bytes())
token = "Bearer "+arg("--api-key")

class Request(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, body=b"", kind="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def authorized(self):
        return hmac.compare_digest(self.headers.get("Authorization", ""), token)

    def do_GET(self):
        self.reply(200 if self.path == "/health" and self.authorized() else 403, b"{}")

    def do_POST(self):
        if self.path != "/v1/chat/completions" or not self.authorized():
            return self.reply(403)
        n = int(self.headers["Content-Length"])
        if not 0 < n < 16*1024*1024:
            return self.reply(413)
        data = json.loads(self.rfile.read(n))
        urls = [p["image_url"]["url"] for m in data["messages"] for p in m["content"]
                if p.get("type") == "image_url"]
        prefix = "data:image/png;base64,"
        if len(urls) != 1 or not urls[0].startswith(prefix) or data.get("stream") is not True:
            return self.reply(400)
        image = base64.b64decode(urls[0][len(prefix):], validate=True)
        if hashlib.sha256(image).hexdigest() != spec["thumbnail_sha256"]:
            return self.reply(422)
        text = spec["transcript"]
        event = {"choices": [{"delta": {"content": text}, "finish_reason": "stop"}]}
        with (work/"received.json").open("x", encoding="utf8") as f:
            json.dump({"thumbnail_sha256": hashlib.sha256(image).hexdigest(),
                       "transcript_sha256": hashlib.sha256(text.encode()).hexdigest()}, f)
        self.reply(200, b"data: "+json.dumps(event).encode()+b"\n\ndata: [DONE]\n\n", "text/event-stream")

with HTTPServer(("127.0.0.1", int(arg("--port"))), Request) as server:
    server.serve_forever()
'''


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def save(path, obj):
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(obj, stream, ensure_ascii=False, indent=2)
        stream.write("\n")


def inventory(root, lock):
    manifest = read(root/"SHA256SUMS.json")
    entries = {LAUNCHER, MAIN, TESS+"/bin/tesseract.exe", TESS+"/bin/tesseract55.dll"}
    entries.update(TESS+"/"+name for name in lock["runtime"]["files_sha256"])
    entries.update(k for k in manifest if k.startswith(TESS+"/"))
    files = {}
    for name in sorted(entries):
        path = root/name
        require(path.resolve().is_relative_to(root) and ".." not in Path(name).parts and
                not Path(name).anchor, "Unsafe package path")
        files[name] = digest(path)
        require(files[name] == manifest[name], f"Package manifest mismatch: {name}")
    for key, value in lock["runtime"]["files_sha256"].items():
        require(files[TESS+"/"+key] == value, f"Changed OCR dependency: {key}")
    return files


def prepare(root, work, files):
    runtime = work/"runtime"
    for name, expected in files.items():
        dest = runtime/name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(root/name, dest)
        require(digest(dest) == expected, f"Copy changed: {name}")
    models = runtime/"models/Qwen3.5-2B"
    models.mkdir(parents=True)
    for name in ("Qwen3.5-2B-Q4_K_M.gguf", "mmproj-F16.gguf"):
        (models/name).touch(exist_ok=False)
    src = work/"replay.py"
    src.write_text(RESPONDER, encoding="utf-8")
    with (work/"build.log").open("xb") as log:
        subprocess.run([sys.executable, "-I", "-m", "PyInstaller", "--onedir", "--noupx",
                        "--name", "llama-server", "--distpath", "dist", "--workpath", "build",
                        "--specpath", ".", str(src)], cwd=work, check=True, timeout=240,
                       env=dict(os.environ, PYINSTALLER_CONFIG_DIR=str(work/"pyi-cache"),
                                TMP=str(work), TEMP=str(work)),
                       stdout=log, stderr=subprocess.STDOUT)
    server = runtime/"vendor/llama.cpp/cpu"
    server.parent.mkdir(parents=True)
    (work/"dist/llama-server").rename(server)
    return runtime


def fixture(name, case, expected):
    path = case/(name+".png")
    if name == "mixed":
        font_path = Path(os.environ["WINDIR"])/"Fonts/msyh.ttc"
        require(digest(font_path) == expected["font_sha256"], "Different YaHei font")
        font = ImageFont.truetype(str(font_path), 48)
        image = Image.new("RGB", (1000, 400), "white")
        for i, line in enumerate(MIXED.splitlines()):
            ImageDraw.Draw(image).text((70, 45+85*i), line, font=font, fill="black")
        text = MIXED
        for char in expected["recovered"]:
            prefix = text[:char["offset"]].split("\n")[-1]
            glyph = Image.new("L", image.size, 255)
            x = 70+font.getlength(prefix+char["text"])-font.getlength(char["text"])
            ImageDraw.Draw(glyph).text((x, 215), char["text"], font=font, fill=0)
            box = ImageOps.invert(glyph).point(lambda v: 255 if v > 127 else 0).getbbox()
            require(list(box) == char["box"] == expected["independent_ink_bounds"][char["text"]],
                    "Independent mixed glyph bounds changed")
    else:
        samples = SOURCE/"tests/fixtures/ocr_official"
        for filename, value in expected["fixture_sha256"].items():
            require(digest(samples/filename) == value, f"Fixture mismatch: {filename}")
        text = (samples/"8071_093.3B.txt").read_text("utf-8")
        with Image.open(samples/"8071_093.3B.tif") as source:
            image = source.convert("RGB")
    image.save(path)
    require(digest(path) == expected["output"]["source_sha256"], f"{name} source changed")
    image.thumbnail((1800, 1800), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    spec = {"transcript": text, "thumbnail_sha256": sha(buffer.getvalue())}
    save(case/"replay.json", spec)
    return path, spec


def launch(runtime, case, image, spec):
    env = {k: v for k, v in os.environ.items() if k in
           ("WINDIR", "SYSTEMROOT", "SYSTEMDRIVE", "COMSPEC", "NUMBER_OF_PROCESSORS")}
    env.update(APPDATA=str(case/"profile"), LOCALAPPDATA=str(case/"local"),
               HOME=str(case), USERPROFILE=str(case), TMP=str(case), TEMP=str(case),
               PATH=str(runtime/TESS/"bin"), OMP_THREAD_LIMIT="1", OPENBLAS_NUM_THREADS="1",
               OT_OCR_REPLAY=str(case))
    mode = ["layout-lang=chi_sim+eng", "psm=6"] if image.stem == "mixed" else ["layout-lang=eng", "psm=3"]
    args = [str(runtime/LAUNCHER), "--run", "--out="+str(case/"output"), "files="+str(image),
            "engine=qwen", "backend=cpu", "lang=auto", "output=both", "dpi=300",
            "qwen-layer=aligned", "qwen-granularity=character", "qwen-transcription=page", *mode]
    save(case/"command.json", args)
    controller = controller_class()
    with (case/"cli.log").open("xb") as log, subprocess.Popen(
            args, cwd=runtime, env=env, stdout=log, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL, **controller.spawn_options) as child:
        tree = controller(child)
        try:
            status = child.wait(timeout=1200)
        finally:
            tree.close()
    require(status == 0, f"Launcher exit {status}, see {case/'cli.log'}")
    proof = read(case/"received.json")
    require(proof == {"thumbnail_sha256": spec["thumbnail_sha256"],
                      "transcript_sha256": sha(spec["transcript"].encode())}, "Wrong replay")

# Digests over sorted canonical offsets. The source archive contains the
# reference input and audit JSON but intentionally excludes local work caches.
SELECTION = {
    "mixed": "4a5978e98d4f31f85f496eafb0fda8e22494b4797f1a0978c955e8a2548813d6",
    "four": "57e82f8beb833c0bf6053fc0c42fc4530d4c7acf9e65140a6afb0dbe0b50595f",
    "primary": "4c6b3dc3917a8e464d41cec0fa406b3b9625576688aa01fe6cf9d8ae06d05f6d",
}
PRIMARY_BOXES = "23c3c09a15685ee329073c7c40468a37a69f76ee4851ad79f44947e442511ef9"


def signature(mapping):
    return sha(json.dumps(sorted(mapping.items()), ensure_ascii=False, separators=(",", ":")).encode())


def geometry(chars):
    boxes = {i: (c["text"], c["box"]) for i, c in chars.items()}
    selections = {i: c["selection_box"] for i, c in chars.items()}
    return boxes, selections


def indexed(report, shift=0):
    rows = report["characters"]
    chars = {c["text_start"]+shift: c for c in rows}
    require(len(chars) == len(rows) and list(chars) == sorted(chars), "Duplicate or unordered positions")
    require(all(c["text_end"] == c["text_start"]+1 and
                c["text"] == report["transcript"][c["text_start"]] for c in rows), "Text offset mismatch")
    return chars


def compare_cache(base, name, report, chars, primary, text):
    # A source-only checkout uses the same pinned geometry digests. If caches
    # were requested, a missing or incomplete reference is always an error.
    if base is None:
        return {}
    if name == "mixed":
        pairs = [("ocr-two/mixed-final/mixed/001_mixed.alignment.json", chars)]
    else:
        pairs = [("ocr-two/verified/four/before.alignment.json", primary),
                 ("ocr-two/verified/four/after.alignment.json", chars),
                 ("red-ocr/four/after.alignment.json", chars)]
    compared = {}
    for filename, actual in pairs:
        reference = read(base/filename)
        require(reference["transcript"] == text, f"Transcript mismatch in {filename}")
        require(geometry(indexed(reference)) == geometry(actual), f"Moved box or selection in {filename}")
        if name == "mixed":
            require(reference == report, "Mixed alignment changed")
        compared[filename] = {"characters": len(actual), "sha256": digest(base/filename)}
    return compared


def verify_pdf(pdf, source, chars, baseline):
    compact = lambda value: "".join(value.split())
    with fitz.open(pdf) as document, Image.open(source) as original:
        require(len(document) == 1, "Expected a single output page")
        page = document[0]
        pixels = page.get_pixmap(dpi=300, alpha=False)
        require(list(original.size) == baseline["size"] and original.size == (pixels.width, pixels.height)
                and pixels.samples == original.convert("RGB").tobytes(), "Changed PDF background")
        text = compact("".join(c["text"] for c in chars.values()))
        require(compact(page.get_text()) == text, "Changed text layer or reading order")
        output = dict(size=list(original.size), rgb_sha256=sha(pixels.samples),
                      source_sha256=digest(source), dpi=300, render_matches_source=True,
                      text_layer_chars=len(text), text_layer_matches=True,
                      coordinates_sha256=signature(geometry(chars)[0]))
        if "search_hits" in baseline:
            output["search_hits"] = {word: len(page.search_for(word)) for word in baseline["search_hits"]}
        require(output == baseline, "Rendered output differs from archived evidence")
        return output


def verify_four(runtime, case, image, doc, chars, shift, expected):
    # The production job has no switch to turn off supplemental layout.
    # Partition by measured provenance, then compare with the archived
    # unsupplemented run, including every selection and its source offset.
    def provenance(row):
        return doc["matches"][row["word_index"]].get("layout_source")

    sparse = "tesseract-sparse-unique-line"
    isolated = "tesseract-primary-isolated-line"
    primary = {i: c for i, c in chars.items() if provenance(c) != sparse}
    primary_boxes, selections = geometry(primary)
    require(len(primary) == 2717 and signature(primary_boxes) == PRIMARY_BOXES
            and signature(selections) == SELECTION["primary"], "Primary layout changed")
    supplement = doc["layout_supplement"]
    require(supplement == expected["supplement"] and supplement["mode"] == 11
            and supplement["added_words"] == sum(w.get("layout_source") == sparse for w in doc["matches"]) == 21
            and len(chars)-len(primary) == 70, "Supplemental lines changed")
    positions = [i for i, c in primary.items() if provenance(c) == isolated]
    words = []
    for word in doc["matches"]:
        if word.get("layout_source") == isolated:
            words.append(dict(word, text_start=word["text_start"]+shift, text_end=word["text_end"]+shift,
                              line_anchor=[i+shift for i in word["line_anchor"]]))
    require(words == expected["primary_word_evidence"] and len(words) == 4 and
            positions == expected["primary_extra_positions"] and len(positions) == 15, "Byline changed")
    contexts = {str(i): dict(box=chars[i]["box"], **chars[i]["geometry_verification"])
                for i in (894, 1358, 1424)}
    require(contexts == expected["contexts"], "Punctuation evidence changed")
    ordered = sorted(c["box"] for c in chars.values())
    for i, a in enumerate(ordered):
        for b in ordered[i+1:]:
            if b[0] >= a[2]:
                break
            require(max(a[1], b[1]) >= min(a[3], b[3]), f"Overlapping boxes {a} and {b}")
    # The app discards its temporary TSV. Independently reproduce the primary
    # detector output with the identical packaged binary, input and models.
    tess = runtime/TESS
    subprocess.run([str(tess/"bin/tesseract.exe"), str(image), str(case/"primary"),
                    "--tessdata-dir", str(tess/"tessdata"), "-l", "eng", "--oem", "1", "--psm", "3",
                    "--dpi", "300", "-c", "hocr_char_boxes=1", "tsv", "hocr"],
                   cwd=case, check=True, timeout=120, env=dict(os.environ, PATH=str(tess/"bin"),
                                                             OMP_THREAD_LIMIT="1"))
    tsv = digest(case/"primary.tsv")
    require(tsv == expected["primary_tsv_sha256"], "Packaged primary TSV differs")
    return primary, dict(primary_from_provenance=len(primary), supplemental_characters=len(chars)-len(primary),
                         supplement=supplement, primary_extra_positions=positions, primary_word_evidence=words,
                         independently_reproduced_tsv_sha256=tsv, overlap_pairs=0, contexts=contexts)


def verify(runtime, case, image, spec, expected, references):
    folder = case/"output"
    name = image.stem
    report_path = folder/("001_"+name+".alignment.json")
    doc = read(report_path)
    text = spec["transcript"]
    # The real llama.cpp client strips outer whitespace. Preserve the raw
    # output, and translate offsets back into the public transcript once.
    shift = len(text)-len(text.lstrip())
    require(doc["transcript"] == text.strip() and doc["granularity"] == "character", "Transcription changed")
    require((folder/"ocr.txt").read_text("utf-8") == f"===== {image.name} =====\n{text.strip()}",
            "Plain text output changed")
    chars = indexed(doc, shift)
    selections = signature(geometry(chars)[1])
    require(selections == SELECTION[name], f"Changed selection bounds for {name}")
    if name == "mixed":
        require(len(chars) == 37 and doc["character_coverage"] == 1 and not doc["rejected_characters"]
                and not doc["unplaced_characters"], "Incomplete mixed page")
        for row in expected["recovered"]:
            char = chars[row["offset"]]
            proof = char["geometry_verification"]
            require((char["text"], char["box"], proof["method"], proof["confidence"]) ==
                    (row["text"], row["box"], row["method"], row["confidence"]), "Changed mixed proof")
        primary = None
        details = dict(recovered=expected["recovered"])
    else:
        require(len(chars) == 2787 and doc["total_characters"] == 3144 and
                len(doc["unplaced_characters"]) == 357, "Changed four-column coverage")
        primary, details = verify_four(runtime, case, image, doc, chars, shift, expected)
    pdf = folder/"ocr_searchable.pdf"
    return dict(**details, positioned=len(chars), original_offset_shift=shift, alignment_sha256=digest(report_path),
                selection_sha256=selections, pdf_sha256=digest(pdf), changed_selection_boxes=0,
                cache_comparisons=compare_cache(references, name, doc, chars, primary, text),
                output=verify_pdf(pdf, image, chars, expected["output"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path, help="Extracted package containing SHA256SUMS.json")
    parser.add_argument("--evidence", required=True, type=Path, help="Fresh directory outside the package")
    parser.add_argument("--case", choices=("mixed", "four", "both"), default="both")
    parser.add_argument("--references", type=Path, help="Require cached baseline JSON files from this .toolchain")
    args = parser.parse_args()
    require(sys.platform == "win32", "The frozen launchers require Windows")
    root, work = args.root.resolve(), args.evidence.resolve()
    require(not work.is_relative_to(root), "Evidence directory must be outside the package")
    work.mkdir(parents=True, exist_ok=False)
    references = args.references
    if references is None and (SOURCE/".toolchain/ocr-two/verified").is_dir():
        references = SOURCE/".toolchain"
    baseline = SOURCE/"docs/assets/ocr-regression.json"
    lock = read(baseline)
    files = inventory(root, lock)
    save(work/"files.json", files)
    runtime = prepare(root, work, files)
    result = {"mode": "authenticated loopback with fixed transcripts", "real_model_inference": False,
              "baseline_sha256": digest(baseline), "manifest_sha256": digest(root/"SHA256SUMS.json"),
              "executables": {key: files[key] for key in (LAUNCHER, MAIN, TESS+"/bin/tesseract.exe")},
              "replay_executable_sha256": digest(runtime/"vendor/llama.cpp/cpu/llama-server.exe")}
    for name in (("mixed", "four") if args.case == "both" else (args.case,)):
        start = time.monotonic()
        case = work/name
        case.mkdir()
        expected = lock["mixed" if name == "mixed" else "four_columns"]
        image, spec = fixture(name, case, expected)
        print(f"Running {name}", flush=True)
        launch(runtime, case, image, spec)
        row = verify(runtime, case, image, spec, expected, references)
        row["seconds"] = round(time.monotonic()-start, 2)
        save(case/"verified.json", row)
        result[name] = row
        print(f"{name} passed with {row['positioned']} positions", flush=True)
    require(files == inventory(root, lock) and all(digest(runtime/p) == h for p, h in files.items()),
            "Runtime files changed during acceptance")
    save(work/"verified.json", result)


if __name__ == "__main__":
    main()
