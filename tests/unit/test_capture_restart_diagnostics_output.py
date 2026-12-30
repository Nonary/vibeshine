"""Check that diagnostics completion messages match the executed fixture path."""

import pathlib
import subprocess
import sys
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests/unit/test_capture_restart_diagnostics.py"


class CaptureRestartDiagnosticsOutputTests(unittest.TestCase):
    def test_focused_run_reports_only_its_executed_checks(self):
        full = subprocess.run([sys.executable, str(FIXTURE), str(ROOT), "g++-15"],
                              check=True, capture_output=True, text=True)
        self.assertIn("routing, privacy, bounds and rate-limit scenarios passed", full.stdout)

        focused = subprocess.run([sys.executable, str(FIXTURE), str(ROOT), "g++-15", "wgc-winrt-overlap"],
                                 check=True, capture_output=True, text=True)
        self.assertIn("scenario=wgc-winrt-overlap", focused.stdout)
        self.assertIn("WinRT overlap", focused.stdout)
        self.assertNotIn("routing, privacy, bounds and rate-limit scenarios passed", focused.stdout)


if __name__ == "__main__":
    unittest.main()
