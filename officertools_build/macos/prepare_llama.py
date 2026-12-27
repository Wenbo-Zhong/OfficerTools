"""Download the Windows-matched Qwen model and build local llama.cpp backends."""
from officertools_build.paths import PROJECT_ROOT as ROOT, lock_path
import json
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

from officertools_build.prepare_ocr_confirmation import prepare_confirmation
from officertools_build.build_support import cached_download, curl_transfer
LOCK = lock_path("llama-lock.json")
OCR_LOCK = lock_path("ocr-model-lock.json")
CACHE = ROOT / ".toolchain/macos-cache"
SOURCE = ROOT / ".toolchain/macos-src/llama.cpp-b11669"
BUILD = ROOT / ".toolchain/macos-builds"
STAGE = ROOT / ".toolchain/release-macos"


def fetch(item):
    curl = shutil.which("curl") or "curl"
    return cached_download(item["urls"], CACHE / item["name"], item["digest"],
                           transfer=curl_transfer(curl, retries=20,
                                                  extra_args=("--speed-limit", "1024", "--speed-time", "30")))


def build_backend(name, metal=False, opencl=False):
    build = BUILD / name
    # The OCR client uses only the local API. A cached upstream web UI can
    # resolve to assets from a newer revision and break a source-pinned build.
    ui_cache = build / "tools/ui/dist"
    if ui_cache.is_dir():
        shutil.rmtree(ui_cache)
    args = [
        "cmake", "-S", str(SOURCE), "-B", str(build),
        "-DCMAKE_BUILD_TYPE=Release",
        "-DBUILD_SHARED_LIBS=OFF",
        "-DGGML_BACKEND_DL=OFF",
        "-DGGML_NATIVE=ON",
        "-DGGML_METAL=" + ("ON" if metal else "OFF"),
        "-DGGML_METAL_EMBED_LIBRARY=ON",
        "-DGGML_OPENCL=" + ("ON" if opencl else "OFF"),
        # Apple's framework implements OpenCL 1.2; 2.0 headers expose the SVM
        # declarations used by llama.cpp without linking unavailable 2.1/3.0 APIs.
        "-DGGML_OPENCL_TARGET_VERSION=200",
        "-DGGML_OPENCL_USE_ADRENO_KERNELS=OFF",
        "-DGGML_OPENCL_EMBED_KERNELS=ON",
        "-DLLAMA_BUILD_SERVER=ON",
        "-DLLAMA_BUILD_TESTS=OFF",
        "-DLLAMA_BUILD_EXAMPLES=OFF",
        "-DLLAMA_BUILD_UI=OFF",
        "-DLLAMA_USE_PREBUILT_UI=OFF",
        "-DLLAMA_BUILD_NUMBER=11669",
        "-DLLAMA_BUILD_COMMIT=620d2225c",
    ]
    if opencl:
        brew = shutil.which("brew")
        if not brew:
            raise RuntimeError("OpenCL headers are needed. Install Homebrew and run: brew install opencl-headers")
        prefix = subprocess.run([brew, "--prefix", "opencl-headers"], check=True,
                                 stdout=subprocess.PIPE, text=True).stdout.strip()
        include = Path(prefix) / "include"
        if not (include / "CL/cl.h").is_file():
            raise RuntimeError("OpenCL headers are missing. Run: brew install opencl-headers")
        args.append("-DOpenCL_INCLUDE_DIR=" + str(include))
    # Extracted upstream source is nested under this application's Git tree.
    # Do not let upstream's build-info probe identify OfficerTools as llama.cpp.
    environment = {**os.environ, "GIT_CEILING_DIRECTORIES": str(SOURCE.parent)}
    subprocess.run(args, check=True, env=environment)
    subprocess.run(["cmake", "--build", str(build), "--config", "Release",
                    "--target", "llama-server", "--parallel",
                    str(max(1, min(8, os.cpu_count() or 4)))], check=True, env=environment)
    executable = build / "bin/llama-server"
    if not executable.is_file():
        raise RuntimeError("llama-server was not produced for " + name)
    target = STAGE / "vendor/llama.cpp" / name / "llama-server"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(executable, target)


def prepare_tesseract():
    brew = shutil.which("brew")
    if not brew:
        raise RuntimeError("Homebrew is needed to collect the macOS Tesseract runtime")
    prefix = subprocess.run([brew, "--prefix", "tesseract"], check=True,
                            stdout=subprocess.PIPE, text=True).stdout.strip()
    binary = Path(prefix) / "bin/tesseract"
    license_file = Path(prefix) / "LICENSE"
    if not binary.is_file() or not license_file.is_file():
        raise RuntimeError("Install Tesseract first: brew install tesseract")
    target_binary = STAGE / "tesseract-bin/tesseract"
    target_binary.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(binary, target_binary)
    data = STAGE / "vendor/tesseract/tessdata"
    data.mkdir(parents=True, exist_ok=True)
    configs = Path(prefix) / "share/tessdata/configs"
    if not configs.is_dir():
        raise RuntimeError("Tesseract output configs are missing: " + str(configs))
    shutil.copytree(configs, data / "configs", dirs_exist_ok=True)
    licenses = STAGE / "licenses/tesseract"
    licenses.mkdir(parents=True, exist_ok=True)
    shutil.copy2(license_file, licenses / "LICENSE")
    lock = json.loads(OCR_LOCK.read_text(encoding="utf-8"))
    curl = shutil.which("curl")
    if not curl:
        raise RuntimeError("curl is required to download Tesseract language data")
    for language, item in lock["models"].items():
        path = CACHE / ("tessdata-fast-4.1.0-" + language + ".traineddata")
        cached_download(item["url"], path, item["sha256"], transfer=curl_transfer(curl, resume=False))
        folder = data.parent / "vertical" if language.endswith("_vert") else data
        folder.mkdir(exist_ok=True)
        shutil.copy2(path, folder / (language + ".traineddata"))
    license_url = "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/4.1.0/LICENSE"
    license_cache = CACHE / "tessdata-fast-4.1.0-LICENSE"
    cached_download(license_url, license_cache, transfer=curl_transfer(curl, resume=False))
    shutil.copy2(license_cache, data / "LICENSE")
    confirmation = prepare_confirmation(
        lock, data.parent, CACHE,
        lambda url, path, expected: fetch({"name": path.name, "digest": expected, "urls": url}))
    shutil.copy2(confirmation / "LICENSE", licenses / "tessdata-best-LICENSE")
    sources = STAGE / "sources/ocr"
    sources.mkdir(parents=True, exist_ok=True)
    shutil.copy2(OCR_LOCK, sources / "MODEL-LOCK.json")
    shutil.copy2(confirmation / "MODELS.json", sources / "CONFIRMATION-MODELS.json")


def prepare():
    if os.name != "posix" or os.uname().sysname != "Darwin" or os.uname().machine != "arm64":
        raise RuntimeError("This macOS release build requires an Apple Silicon Mac")
    if not shutil.which("cmake"):
        raise RuntimeError("CMake is required. Install it with Homebrew or add it to PATH.")
    lock = json.loads(LOCK.read_text(encoding="utf-8"))
    items = {item["name"]: item for item in lock}
    source_item = items["llama-b11669-source.tar.gz"]
    archive = fetch(source_item)
    if not SOURCE.is_dir():
        SOURCE.parent.mkdir(parents=True, exist_ok=True)
        with tarfile.open(archive, "r:gz") as bundle:
            bundle.extractall(SOURCE.parent, filter="data")
        extracted = SOURCE.parent / "llama.cpp-b11669"
        if extracted != SOURCE and extracted.exists():
            extracted.rename(SOURCE)
    if STAGE.exists():
        shutil.rmtree(STAGE)
    STAGE.mkdir(parents=True)
    models = STAGE / "models/Qwen3.5-2B"
    models.mkdir(parents=True)
    for source_name, target_name in (
        ("Qwen3.5-2B-Q4_K_M.gguf", "Qwen3.5-2B-Q4_K_M.gguf"),
        ("Qwen3.5-2B-mmproj-F16.gguf", "mmproj-F16.gguf"),
        ("Qwen3.5-LICENSE", "LICENSE"),
    ):
        shutil.copy2(fetch(items[source_name]), models / target_name)
    licenses = STAGE / "licenses/llama.cpp"
    licenses.mkdir(parents=True)
    shutil.copy2(SOURCE / "LICENSE", licenses / "LICENSE")
    sources = STAGE / "sources/llama.cpp"
    sources.mkdir(parents=True)
    shutil.copy2(archive, sources / archive.name)
    prepare_tesseract()
    build_backend("metal", metal=True)
    build_backend("opencl", opencl=True)
    build_backend("cpu")
    print("Prepared Qwen3.5-2B and llama.cpp Metal/OpenCL/CPU runtimes", flush=True)


if __name__ == "__main__":
    prepare()
