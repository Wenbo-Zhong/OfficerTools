"""Run the relevant real regression suites in a minimal frozen component."""
import importlib
from pathlib import Path
import sys
import unittest

root = Path(sys.argv[1]).resolve()
modules = (
    "test_original_evidence", "test_original_alignment_ui", "test_photo_match",
    "test_watermark_matching", "test_dicom_original", "test_dicom_jpeg",
    "test_dicom_rendering", "test_dicom_enhanced",
)
suite = unittest.TestSuite()
for name in modules:
    module = importlib.import_module(name)
    if hasattr(module, "ROOT"):
        module.ROOT = root
    suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(module))
result = unittest.TextTestRunner(verbosity=2).run(suite)
print("EVIDENCE_ROOT", root)
print("FROZEN", getattr(sys, "frozen", False))
print("RESULT", result.testsRun, "failures", len(result.failures),
      "errors", len(result.errors), "skips", len(result.skipped))
sys.exit(not result.wasSuccessful() or bool(result.skipped))
