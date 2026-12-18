import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


RUNNER = Path(__file__).with_name("runner.py").resolve()


class IntakeTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.checkout = Path(scratch.name)
        self.git("init", "-q")
        self.git("commit", "--allow-empty", "-qm", "Baseline")

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
             "-c", "commit.gpgsign=false", *args], cwd=self.checkout, text=True
        ).strip()

    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(RUNNER), *args], cwd=self.checkout,
                              text=True, capture_output=True)

    def read_output(self, *args):
        result = self.run_cli(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_status_preserves_the_original_revision_across_processes(self):
        baseline = self.git("rev-parse", "HEAD")
        request = "Count each link's redirects"
        first = self.read_output("start", request)
        self.assertEqual(first["requirement"], request)
        self.assertEqual(first["phase"], "intake")
        self.assertEqual(first["base_commit"], baseline)

        self.git("commit", "--allow-empty", "-qm", "Advance HEAD")
        second = self.read_output("start", request)
        self.assertNotEqual(first["run_id"], second["run_id"])
        self.assertEqual(second["base_commit"], self.git("rev-parse", "HEAD"))
        self.assertEqual(self.read_output("status", first["run_id"]), first)

    def test_invalid_requests_leave_no_run_directory(self):
        blank = self.run_cli("start", "   ")
        self.assertNotEqual(blank.returncode, 0)
        self.assertIn("nonblank", blank.stderr)
        missing = self.run_cli("status", "missing")
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("Unknown run ID", missing.stderr)
        self.assertFalse((self.checkout / ".runs").exists())
