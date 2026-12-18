from contextlib import chdir
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from delivery import runner


class AnalysisTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.database = Path(scratch.name) / "workflow.db"
        self.enterContext(chdir(scratch.name))
        runner.git("init", "-q")
        Path("README.md").write_text("Fixture", encoding="utf-8")
        runner.git("add", "README.md")
        self.commit("Baseline")
        self.run_id = runner.start(self.database, "Track visits")
        self.proposal = {
            "intent": "Count redirects",
            "acceptance_criteria": ["A successful redirect increases the total by one"],
            "impacted_files": ["README.md"],
            "open_questions": [],
        }

    def commit(self, message):
        runner.git("-c", "user.name=Test", "-c", "user.email=test@example.org",
                   "-c", "commit.gpgsign=false", "commit", "--allow-empty", "-qm", message)

    def test_uses_saved_revision_and_reuses_the_result(self):
        baseline = runner.git("rev-parse", "HEAD")
        self.commit("Advance HEAD")

        def inspect(checkout, scratch, requirement):
            self.assertEqual(runner.git("-C", str(checkout), "rev-parse", "HEAD"), baseline)
            self.assertEqual(requirement, "Track visits")
            return self.proposal

        with patch("delivery.analysis.ask_codex", side_effect=inspect) as model:
            runner.analyze_run(self.database, self.run_id)
            runner.analyze_run(self.database, self.run_id)
            model.assert_called_once()
        saved = runner.status(self.database, self.run_id)
        self.assertEqual(saved["phase"], "design_review")
        self.assertEqual(saved["analysis"], self.proposal)

    def test_ambiguity_pauses_for_clarification(self):
        self.proposal["open_questions"] = ["Should automated clients count?"]
        with patch("delivery.analysis.ask_codex", return_value=self.proposal):
            runner.analyze_run(self.database, self.run_id)
        self.assertEqual(runner.status(self.database, self.run_id)["phase"], "clarification")

    def test_invalid_output_leaves_intake_retryable(self):
        for invalid in ({"impacted_files": ["missing.java"]}, {"acceptance_criteria": []}):
            with patch("delivery.analysis.ask_codex", return_value=self.proposal | invalid):
                with self.assertRaises(ValueError):
                    runner.analyze_run(self.database, self.run_id)
            self.assertEqual(runner.status(self.database, self.run_id)["phase"], "intake")
