"""Exercise isolated imports across the new runtime and build boundaries."""
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ModuleBoundaryTests(unittest.TestCase):
    def test_persistent_state_can_load_without_tk(self):
        subprocess.run(
            [sys.executable, "-c",
             "import sys; sys.modules['tkinter'] = None; "
             "from officertools.state import state_dir; "
             "assert state_dir().name == 'OfficerTools'"],
            cwd=ROOT, check=True,
        )

    def test_pdf_and_ui_imports_do_not_depend_on_import_order(self):
        for module in ("officertools.engine.pdf.analysis", "officertools.engine.pdf.scan",
                       "officertools.engine.pdf.watermarks", "officertools.engine.office",
                       "officertools.ui.viewers", "officertools.ui.tasks", "officertools.ui.app"):
            with self.subTest(module=module):
                subprocess.run(
                    [sys.executable, "-c",
                     "import importlib, sys; importlib.import_module(sys.argv[1]); "
                     "from officertools.engine.dispatch import HANDLERS; "
                     "from officertools.ui import App, ToolWindow; "
                     "assert HANDLERS['pdf-deskew'].__module__ == 'officertools.engine.pdf.scan'; "
                     "assert HANDLERS['screen-record'].__module__ == 'officertools.engine.media.recording'",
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
