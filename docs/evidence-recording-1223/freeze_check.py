"""Minimal frozen recording component, independent of the full release package."""
import sys
import unittest
from pathlib import Path

from test_recording_alignment import DeviceRulesTests, MixerOracleTests, RealMediaTests
from officertools.engine.media.recording_devices import mac_devices, mac_capture_helper
from officertools.ui import App, ToolWindow
from officertools.engine.media.mix_export import audio_mix
from officertools.paths import application_root

print("FROZEN", getattr(sys, "frozen", False))
helper = Path(mac_capture_helper())
assert helper.is_file()
if getattr(sys, "frozen", False):
    assert helper.parent == application_root() / "vendor/Library/bin", helper
print("BUNDLED_CAPTURE", helper)
print("DEVICES", mac_devices())
suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromTestCase(case)
                           for case in (DeviceRulesTests, MixerOracleTests, RealMediaTests))
result = unittest.TextTestRunner(verbosity=2).run(suite)
print("RESULT", result.testsRun, "failures", len(result.failures),
      "errors", len(result.errors), "skips", len(result.skipped))
sys.exit(not result.wasSuccessful() or bool(result.skipped))
