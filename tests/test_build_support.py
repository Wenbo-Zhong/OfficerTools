"""Use real small files and hook collection, never download release payloads."""
import hashlib
import importlib.metadata
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
from officertools_build.build_support import cached_download, copy_python_notices, curl_transfer, sha256
from officertools_build.freeze import dependency_arguments, pillow_resources, spec_dependencies
from officertools_build.paths import lock_path
from officertools_build import python_sources
from officertools_build.prepare_slideshow import player_geometry, verify_player


class PlayerPairTests(unittest.TestCase):
    def test_stale_source_rules_and_wrong_player_rejected_before_copy(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "player.exe"
            target.write_bytes(b"fixture only")
            source = "packaging/windows/slideshow_player.cpp"
            expected = (ROOT / source).read_bytes()
            header = player_geometry("cpp")

            def write(cpp, rules):
                with zipfile.ZipFile(target.parent / "source.zip", "w") as archive:
                    archive.writestr(source, cpp)
                    archive.writestr("packaging/windows/slideshow_rules.h", rules)
                    archive.writestr("BUILD.txt", "Template SHA256: " + sha256(target) + "\n")

            for cpp, rules in ((b"old", header), (expected, "old rules")):
                write(cpp, rules)
                with self.assertRaisesRegex(RuntimeError, "prepare_slideshow"):
                    verify_player(target)
            write(expected, header)
            verify_player(target)
            target.write_bytes(b"different build")
            with self.assertRaisesRegex(RuntimeError, "do not match"):
                verify_player(target)


class DownloadTests(unittest.TestCase):
    def test_cached_files_are_verified_replaced_and_reused(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "source.bin"
            source.write_bytes(b"small pinned release fixture")
            expected = hashlib.sha256(source.read_bytes()).hexdigest()
            target = root / "cache/artifact.bin"
            self.assertEqual(cached_download(source.as_uri(), target, expected), target)
            self.assertEqual(sha256(target), expected)
            source.unlink()
            # A correct cache must be usable entirely offline.
            self.assertEqual(cached_download(source.as_uri(), target, expected), target)
            source.write_bytes(b"small pinned release fixture")
            target.write_bytes(b"corrupt cache")
            cached_download(source.as_uri(), target, expected)
            self.assertEqual(target.read_bytes(), source.read_bytes())

    def test_mismatched_transfer_is_not_promoted_and_bad_partial_is_removed(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source, target = root / "bad.bin", root / "target.bin"
            source.write_bytes(b"wrong download")
            target.write_bytes(b"old file")
            with self.assertRaisesRegex(RuntimeError, "SHA256 mismatch"):
                cached_download(source.as_uri(), target, "0" * 64)
            self.assertEqual(target.read_bytes(), b"old file")
            self.assertFalse(target.with_suffix(".bin.part").exists())

    def test_completed_partial_is_promoted_without_network(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "target.bin"
            partial = target.with_suffix(".bin.part")
            partial.write_bytes(b"completed transfer")
            cached_download("file:///missing", target, sha256(partial))
            self.assertEqual(target.read_bytes(), b"completed transfer")
            self.assertFalse(partial.exists())

    def test_interrupted_transfer_preserves_partial_for_resume(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "target.bin"
            def interrupted(_url, path):
                path.write_bytes(b"partial")
                raise OSError("interrupted")
            with self.assertRaisesRegex(OSError, "interrupted"):
                cached_download("unused", target, "0" * 64, transfer=interrupted)
            self.assertFalse(target.exists())
            self.assertEqual(target.with_suffix(".bin.part").read_bytes(), b"partial")

    @unittest.skipUnless(shutil.which("curl"), "curl unavailable")
    def test_curl_transport_verifies_real_local_download(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "source.bin"
            source.write_bytes(b"curl local fixture")
            target = Path(folder) / "cache/target.bin"
            cached_download(source.as_uri(), target, sha256(source),
                            transfer=curl_transfer(extra_args=("--silent", "--show-error")))
            self.assertEqual(target.read_bytes(), source.read_bytes())


class PackagingPolicyTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "darwin", "macOS dynamic layout library")
    def test_macos_pillow_dynamic_library_keeps_the_actual_dlopen_name_and_license(self):
        import ctypes.util
        from PIL import features
        datas, binaries = pillow_resources("darwin")
        name = ctypes.util.find_library("fribidi")
        if not features.check("raqm") or not name or not Path(name).is_file():
            self.assertEqual((datas, binaries), ([], []))
            return
        self.assertEqual(binaries, [(name, ".")])
        self.assertEqual(Path(binaries[0][0]).name, "libfribidi.dylib")
        self.assertTrue(Path(datas[0][0]).is_file())
        self.assertEqual(datas[0][1], "licenses/fribidi")
        arguments = dependency_arguments("darwin")
        pairs = [arguments[index:index+2] for index in range(0, len(arguments), 2)]
        self.assertIn(["--add-binary", name + ":."], pairs)
        self.assertIn(["--add-data", datas[0][0] + ":licenses/fribidi"], pairs)

    def test_shared_source_staging_generates_compatible_manifest_without_network(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            lock_folder = root / "officertools_build/locks"
            lock_folder.mkdir(parents=True)
            target = root / "python-sources"
            target.mkdir()
            lock = []
            for name, version in python_sources.PACKAGES.items():
                filename = name + "-" + version + ".tar.gz"
                path = target / filename
                path.write_bytes(name.encode())
                lock.append({"name": name, "version": version, "file": filename,
                             "sha256": sha256(path), "url": "file:///missing/" + filename})
            (lock_folder / "python-source-lock.json").write_text(json.dumps(lock))
            with patch("officertools_build.paths.LOCK_ROOT", lock_folder), \
                    patch.object(python_sources, "TARGET", target), \
                    patch.object(python_sources, "cached_download", wraps=cached_download) as fetch:
                # Only MuPDF is absent from the package lock; provide its tiny test artifact.
                def transfer(url, path, expected):
                    if path.name.startswith("mupdf-"):
                        path.write_bytes(b"MuPDF source fixture")
                        return path
                    return cached_download(url, path, expected)
                fetch.side_effect = transfer
                python_sources.prepare()
            manifest = json.loads((target / "python-source-components.json").read_text())
            self.assertEqual(manifest[:-1], lock)
            self.assertEqual((manifest[-1]["name"], manifest[-1]["version"]), ("MuPDF", "1.24.10"))
            self.assertEqual(len(manifest), len(python_sources.PACKAGES) + 1)

    def test_notices_include_nested_relative_paths_and_supplements(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            installed = root / "installed"
            info = installed / "sample-1.0.dist-info"
            (info / "licenses").mkdir(parents=True)
            (info / "METADATA").write_text("Metadata-Version: 2.1\nName: sample\nVersion: 1.0\n")
            (info / "licenses/NOTICE").write_text("upstream notice")
            (root / "COPYING").write_text("external copy")
            (installed / "ordinary.txt").write_text("not a notice")
            (info / "RECORD").write_text("sample-1.0.dist-info/licenses/NOTICE,,\n../COPYING,,\nordinary.txt,,\n")
            distribution = importlib.metadata.PathDistribution(info)
            stage = root / "release"
            copy_python_notices(stage, [distribution])
            self.assertEqual((stage / "licenses/python-packages/sample-1.0/"
                              "sample-1.0.dist-info/licenses/NOTICE").read_text(), "upstream notice")
            self.assertEqual((stage / "licenses/python-packages/sample-1.0/COPYING").read_text(), "external copy")
            self.assertFalse((stage / "licenses/python-packages/sample-1.0/ordinary.txt").exists())
            for relative in ("licenses/python-packages/pyclipper-1.4.0/Boost-1.0.txt",
                             "licenses/jpeg-6b/README"):
                self.assertTrue((stage / relative).is_file())

    def test_shared_source_entry_retains_target_pins_and_third_party_packaging(self):
        self.assertEqual(python_sources.TARGET, ROOT / ".toolchain/python-sources")
        lock = json.loads(lock_path("python-source-lock.json").read_text())
        pinned = {item["name"]: item["version"] for item in lock}
        self.assertEqual({name: pinned[name] for name in python_sources.PACKAGES}, python_sources.PACKAGES)
        script = ("from packaging.version import Version; "
                  "from officertools_build.python_sources import prepare; "
                  "assert Version('3.12') > Version('3.11'); "
                  "assert prepare.__module__ == 'officertools_build.python_sources'")
        subprocess.run([sys.executable, "-c", script], cwd=ROOT, check=True)

    def test_all_platforms_collect_office_crypto_and_vector_dependencies(self):
        for platform in ("darwin", "linux", "win32"):
            with self.subTest(platform=platform):
                arguments = dependency_arguments(platform)
                for option, module in (("--collect-submodules", "officertools"),
                                       ("--collect-submodules", "pyclipper"),
                                       ("--collect-submodules", "fontTools.ttLib"),
                                       ("--collect-all", "pptx"),
                                       ("--collect-all", "docx"),
                                       ("--hidden-import", "Cryptodome.Cipher.AES")):
                    self.assertIn([option, module], [arguments[index:index+2]
                                                    for index in range(0, len(arguments), 2)])
                self.assertEqual("PIL._tkinter_finder" in arguments, platform == "linux")
                self.assertEqual("PIL.ImageGrab" in arguments, platform == "win32")

    def test_windows_spec_keeps_real_pptx_templates_and_hidden_dependencies(self):
        datas, binaries, hidden = spec_dependencies("win32")
        paths = {Path(source).name for source, _destination in datas}
        self.assertIn("default.pptx", paths)
        self.assertIn("default-header.xml", paths)
        self.assertIn("default-footer.xml", paths)
        self.assertTrue(any(Path(source).name == "hdrftr.py" and destination == "docx/parts"
                            for source, destination in datas))
        self.assertTrue(any(Path(source).name == "__init__.py" and destination == "pptx/oxml"
                            for source, destination in datas))
        for module in ("officertools.platform_support", "officertools.runtime", "pptx.oxml",
                       "Cryptodome.Cipher.AES", "pyclipper", "PIL.ImageGrab"):
            self.assertIn(module, hidden)
        for module in ("officertools.ui.app", "officertools.ui.tasks", "officertools.engine.pdf.scan",
                       "officertools.engine.media.recording"):
            self.assertIn(module, hidden)
        self.assertFalse(any(name.startswith("officertools_build") for name in hidden))
        self.assertIsInstance(binaries, list)


if __name__ == "__main__":
    unittest.main()
