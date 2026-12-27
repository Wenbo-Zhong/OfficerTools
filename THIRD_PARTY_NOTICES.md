# Third-party software in the platform releases

OfficerTools is Copyright (C) 2026 Wenbo Zhong and is distributed under
GNU Affero General Public License version 3 or later (AGPL-3.0-or-later).
See `LICENSE`. This release's application source is included in
`sources/OfficerTools-source.zip`.

The complete release includes the following independently executed components:

Platform component manifests identify the actual bundled builds. On macOS,
`components-macos-media.json` records the installed Homebrew versions of FFmpeg,
FFprobe and their linked media libraries. Their matching source archives and
installed formulae are under `sources/media/` and `licenses/media/`; x264 source
is pinned to the installed formula's complete Git revision. The application
source archive has a per-file SHA-256 manifest that includes current uncommitted
source changes.

| Component | Version | License | Upstream |
| --- | --- | --- | --- |
| Ghostscript | 10.08.0 | AGPL-3.0-or-later, with upstream exceptions and third-party notices | https://ghostscript.com/ |
| Poppler / pdftoppm | 26.09.0 | GPL-2.0-or-later; see per-file terms | https://poppler.freedesktop.org/ |
| FFmpeg (GPL build, shared libraries) | 9.0.2 | GPL-3.0-or-later | https://ffmpeg.org/ |
| PyMuPDF / MuPDF | 1.24.11 / 1.24.10 | AGPL-3.0 and per-file terms | https://github.com/pymupdf/PyMuPDF |
| ReportLab | 4.2.5 | BSD | https://www.reportlab.com/ |
| python-docx | 1.1.2 | MIT | https://github.com/python-openxml/python-docx |
| python-pptx | 1.0.2 | MIT | https://github.com/scanny/python-pptx |
| openpyxl | 3.1.5 | MIT | https://openpyxl.readthedocs.io/ |
| XlsxWriter | 3.2.9 | BSD-2-Clause | https://github.com/jmcnamara/XlsxWriter |
| et_xmlfile | 2.0.0 | MIT | https://foss.heptapod.net/openpyxl/et_xmlfile |
| pdf417gen | 0.8.1 | MIT | https://github.com/ihabunek/pdf417-py |
| pyzipper | 0.3.6 | MIT | https://github.com/danifus/pyzipper |
| pyclipper | 1.4.0 | MIT; bundled Clipper uses the Boost Software License 1.0 | https://github.com/fonttools/pyclipper |
| fonttools | 4.61.1 | MIT | https://github.com/fonttools/fonttools |
| PyCryptodome (Cryptodome namespace) | 3.24.2 | BSD / public domain; see per-file terms | https://www.pycryptodome.org/ |
| Tesseract | 5.5.0 (Windows), 5.5.3 (macOS) | Apache-2.0 | https://github.com/tesseract-ocr/tesseract |
| tessdata_fast (eng, chi_sim, chi_tra, chi_sim_vert, chi_tra_vert, osd) | 4.1.0 | Apache-2.0 | https://github.com/tesseract-ocr/tessdata_fast |
| tessdata_best (eng, chi_sim, chi_tra, character and word crop confirmation) | e12c65a915945e4c28e237a9b52bc4a8f39a0cec | Apache-2.0 | https://github.com/tesseract-ocr/tessdata_best |
| llama.cpp | b11669, v0.7.0 source commit 620d2225c | MIT and bundled dependency notices | https://github.com/ggml-org/llama.cpp |
| Qwen3.5-2B, Q4_K_M GGUF + F16 visual projector | Unsloth conversion revision f6d5376be1edb4d416d56da11e5397a961aca8ae | Apache-2.0 | https://huggingface.co/unsloth/Qwen3.5-2B-GGUF |

Copyright in these components belongs to their respective authors. The project
license does not replace or remove their license terms. No upstream endorsement
is implied. The release contains no `--enable-nonfree` FFmpeg build.

Matching upstream source archives accompany the binaries in `sources/`.
The added Python PDF/layout/barcode/encryption dependencies, NumPy 2.2.6 for scan
preprocessing and opt-in original gray JPEG encoding, and their source hashes are in
`sources/python-packages/`; their supplied licenses are collected under
`licenses/python-packages/`. The matching MuPDF source archive is supplied
separately alongside PyMuPDF, whose setup.py records the upstream version and
build configuration.
The original gray JPEG encoder is based in part on the work of the Independent
JPEG Group. The IJG 6b AAN transform, quantization and MCU padding rules were
ported to NumPy row batches with explicit float stores and a Python entropy
writer. This software is based in part on the work of the Independent JPEG
Group. The complete unaltered IJG 6b README, copyright and terms are supplied
in `licenses/jpeg-6b/README` and the accompanying application source archive.
OCR engine/library sources, original build recipes and notices are in
`sources/ocr/` and `licenses/ocr/`. The unmodified English, Simplified Chinese,
Traditional Chinese and orientation models are in `vendor/tesseract/tessdata/`.
Their hashes and versioned upstream links are in `sources/ocr/MODELS.json`.
The three language models for crop confirmation, their manifest and license
are in `vendor/tesseract/confirmation/`.
The release does not contain the other languages from the training-data archive.
llama.cpp source and build files are in `sources/llama.cpp/`. Its MIT license,
vendored dependency notices and the binary distribution's LLVM OpenMP notice
are in `licenses/llama.cpp/`. Microsoft runtime notices remain in their shared
vendor license folders. Qwen model artifacts and their license are under
`models/Qwen3.5-2B/`; exact binary/model/source URLs and SHA256 digests are in
`components-llama.json` and the application's `officertools_build/locks/llama-lock.json`.
The GGUF files are a quantized conversion of Qwen/Qwen3.5-2B, not a new model
trained by OfficerTools. No upstream endorsement is implied.
For conda-forge binaries, the complete packaged build recipes, local inputs,
patches and dependency/compiler metadata accompany them in
`licenses/<package-version>/package-info/`. Exact versions, binary package URLs,
source URLs and source SHA256 hashes are recorded in `components.json`.
Retain all of these materials when distributing the release. The Ghostscript
binary is extracted without modification from the official AGPL installer;
its corresponding source distribution contains build instructions and licenses.

Dependent libraries keep their original licenses, including GPL, LGPL, BSD,
MIT, Apache and other upstream terms. Their notices and build metadata are
preserved alongside the sources. Shared libraries remain replaceable.
Microsoft runtime DLLs are redistributable components with their original
license terms, not relicensed as AGPL. Their supplied notices are retained.

Python, Tcl/Tk and Python package notices are in `licenses/`. The PyInstaller
bootloader's license exception is included with its notices. Fonts and CMap
data retain their own notices. The complete portable release targets 64-bit
Windows 10 or newer. Windows 7, Windows 8 and Windows 8.1 are not supported.

This package is supplied without warranty, as described in the applicable
licenses. Source and build scripts for OfficerTools are included so recipients
can inspect, modify, rebuild and redistribute it under the AGPL terms.

Individual tool EXEs are native launchers compiled without the C runtime and
import only Windows system DLLs. They delegate to the shared OfficerTools
application; Python and conversion dependencies are not embedded in each
launcher. Their complete C source and GCC build command are included in the
application source archive.

The EXE/SCR slideshow template is a separate native player. It links the
MinGW-w64 C/C++ runtime statically and uses Windows GDI+, multimedia and window
APIs. GCC runtime libraries use GPL-3.0-or-later with GCC Runtime Library
Exception 3.1; MinGW-w64 and winpthreads retain their supplied notices.
`vendor/slideshow/source.zip` contains the player's complete source, build
command, compiler version, template hash and runtime notices. EXE/SCR exports
include a copy of this archive; retain it when distributing the exported player.
Input images and music are not relicensed by the export operation.
