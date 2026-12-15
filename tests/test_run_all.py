import tempfile
import unittest
import subprocess
from pathlib import Path
from unittest.mock import patch

import run_all


class RunnerTests(unittest.TestCase):
    def run_suite(self, log, stderr=""):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "test-results").mkdir()
            (root / "test-results/tst_probe.txt").write_text(
                log + "\nTotals: 3 passed, 0 failed, 1 skipped\n", encoding="utf-8"
            )
            result = subprocess.CompletedProcess([], 0, "", stderr)
            with (
                patch.object(run_all, "ROOT", root),
                patch.object(run_all.subprocess, "run", return_value=result),
            ):
                return run_all.run(Path("tst_probe.qml"))

    def test_platform_warning_and_skip(self):
        result = self.run_suite("QWARN : This plugin does not support createPlatformOpenGLContext!")
        self.assertTrue(result["ok"])
        self.assertEqual((result["passed"], result["failed"], result["skipped"]), (3, 0, 1))

    def test_errors_override_successful_totals(self):
        for diagnostic in (
            "TypeError: Property 'resolvedIndex' of object [null] is not a function",
            "attempted to evaluate a function in an invalid context",
            "Object or context destroyed during incubation",
            "Member data of the object ETransfer_QMLTYPE_1 overrides a member of the base object.",
            "QML EToolTip: cannot find any window to open popup in.",
            'There are still "2" items in the process of being created at engine destruction.',
        ):
            with self.subTest(diagnostic=diagnostic):
                result = self.run_suite(diagnostic)
                self.assertFalse(result["ok"])
                self.assertIn(diagnostic, result["errors"])
        self.assertFalse(self.run_suite("", "ReferenceError: control is not defined")["ok"])


if __name__ == "__main__":
    unittest.main()
