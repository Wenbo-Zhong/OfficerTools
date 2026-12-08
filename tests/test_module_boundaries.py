"""Exercise isolated imports across the new runtime and build boundaries."""
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ModuleBoundaryTests(unittest.TestCase):
    def test_dispatch_loads_only_the_selected_engine(self):
        script = """
import sys, tempfile
from pathlib import Path
from officertools.engine.dispatch import HANDLERS, run
from officertools.engine.common import Job
engines = ('files', 'images', 'pdf', 'pdf_office', 'dicom', 'ocr', 'swf', 'office',
           'capture', 'system_tools', 'chm_tool', 'media')
assert not any('officertools.engine.' + name in sys.modules for name in engines)
assert len(HANDLERS) > 60
with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    source = root / 'data.txt'
    source.write_bytes(b'checksum input')
    result = run(Job('checksum', {'files': str(source)}, root / 'output'))
    import hashlib
    assert hashlib.sha256(source.read_bytes()).hexdigest() in result.message
assert 'officertools.engine.files' in sys.modules
assert not any('officertools.engine.' + name in sys.modules for name in engines if name != 'files')
assert HANDLERS['pdf-deskew'].__module__ == 'officertools.engine.pdf.scan'
assert 'officertools.engine.ocr' not in sys.modules
assert 'officertools.engine.dicom' not in sys.modules
"""
        subprocess.run([sys.executable, "-c", script], cwd=ROOT, check=True)

    def test_persistent_state_can_load_without_tk(self):
        subprocess.run(
            [sys.executable, "-c",
             "import sys; sys.modules['tkinter'] = None; "
             "from officertools.state import state_dir; "
             "assert state_dir().name == 'OfficerTools'"],
            cwd=ROOT, check=True,
        )

    def test_engine_and_ui_imports_do_not_depend_on_import_order(self):
        for module in ("officertools.engine.pdf.analysis", "officertools.engine.pdf.scan",
                       "officertools.engine.pdf.watermarks", "officertools.engine.office",
                       "officertools.ui.viewers", "officertools.ui.tasks", "officertools.ui.app",
                       "officertools.engine.ocr_geometry.ink",
                       "officertools.engine.ocr_geometry.confirmation",
                       "officertools.engine.ocr_geometry.latin",
                       "officertools.engine.ocr_geometry.cjk_refine",
                       "officertools.engine.ocr_geometry.cjk_edges",
                       "officertools.engine.ocr_geometry.measured",
                       "officertools.engine.ocr_geometry.cjk_anchored",
                       "officertools.engine.ocr_geometry.symbols"):
            with self.subTest(module=module):
                subprocess.run(
                    [sys.executable, "-c",
                     "import importlib, sys; importlib.import_module(sys.argv[1]); "
                     "from officertools.engine.dispatch import HANDLERS; "
                     "from officertools.ui import App, ToolWindow; "
                     "assert HANDLERS['pdf-deskew'].__module__ == 'officertools.engine.pdf.scan'; "
                     "assert HANDLERS['screen-record'].__module__ == 'officertools.engine.media.recording'; "
                     "from officertools.engine.ocr_geometry import cjk, refine_latin; "
                     "assert cjk('中') and not cjk('A'); "
                     "assert refine_latin.__module__ == 'officertools.engine.ocr_geometry.latin'",
                     module], cwd=ROOT, check=True,
                )

    def test_build_module_help_is_usable_without_application_ui(self):
        for module in ("officertools_build.freeze", "officertools_build.prepare_slideshow"):
            with self.subTest(module=module):
                completed = subprocess.run(
                    [sys.executable, "-m", module, "--help"], cwd=ROOT,
                    check=True, capture_output=True, text=True,
                )
                self.assertIn("usage:", completed.stdout)


if __name__ == "__main__":
    unittest.main()
