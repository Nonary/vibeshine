"""Check admission CTest registrations with and without a bundled driver."""

import os
import pathlib
import re
import subprocess
import tempfile
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[2]


class CaptureFixtureRegistrationTests(unittest.TestCase):
    def test_external_only_and_bundled_driver_registrations(self):
        source = (ROOT / "tests/CMakeLists.txt").read_text()
        start = source.index("        add_test(NAME test_component_display_capture_admission\n")
        end = source.index("        add_test(NAME test_component_vhf_gamepad_input_replay", start)
        registrations = source[start:end]
        explicit = {
            "test_component_display_capture_admission",
            "test_component_display_capture_admission_wgc_hdr_error",
            "test_component_display_capture_admission_positional_driver",
            "test_component_display_capture_admission_positional_full",
        }
        default = "test_component_display_capture_admission_default_source"

        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as temp:
            for bundled in (None, "libvirtualdisplay-linux", "libvirtualdisplay"):
                with self.subTest(bundled=bundled):
                    project = pathlib.Path(temp) / (bundled or "external-only")
                    project.mkdir()
                    external = project / "external-driver"
                    external.mkdir()
                    if bundled:
                        header = (project / "third-party" / bundled / "src/driver/include"
                                  / "virtual_display/driver/frame_ring_lifetime.h")
                        header.parent.mkdir(parents=True)
                        header.touch()
                    (project / "CMakeLists.txt").write_text(
                        "cmake_minimum_required(VERSION 3.20)\n"
                        "project(CaptureFixtureRegistration LANGUAGES NONE)\n"
                        "enable_testing()\n"
                        f'set(SUNSHINE_TEST_REPOSITORY_ROOT "{project}")\n'
                        f'set(_sunshine_test_libvirtualdisplay_source "{external}")\n'
                        'set(SUNSHINE_TEST_PYTHON_EXECUTABLE "python3")\n'
                        + registrations
                    )
                    subprocess.run(["cmake", "-S", str(project), "-B", str(project / "build")],
                                   check=True, capture_output=True, text=True)
                    ctest = (project / "build/CTestTestfile.cmake").read_text()
                    names = set(re.findall(r"test_component_display_capture_admission(?:_\w+)?", ctest))
                    self.assertEqual(names, explicit | ({default} if bundled else set()))


if __name__ == "__main__":
    unittest.main()
