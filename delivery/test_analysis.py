from contextlib import chdir
import json
import sqlite3
import subprocess
import sys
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

    def test_outage_pauses_without_saving_diagnostics_and_can_resume(self):
        with patch("delivery.analysis.ask_codex", side_effect=RuntimeError("sensitive output")):
            with self.assertRaisesRegex(RuntimeError, "retry analyze"):
                runner.analyze_run(self.database, self.run_id)
        saved = runner.status(self.database, self.run_id)
        self.assertEqual(saved["phase"], "analysis_blocked")
        self.assertNotIn("sensitive output", json.dumps(saved))
        with self.assertRaises(ValueError):
            runner.execute_run(self.database, self.run_id)
        with patch("delivery.analysis.ask_codex", return_value=self.proposal):
            runner.analyze_run(self.database, self.run_id)
        self.assertEqual(runner.status(self.database, self.run_id)["phase"], "design_review")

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

    def test_review_persists_across_processes_and_cannot_be_overwritten(self):
        with patch("delivery.analysis.ask_codex", return_value=self.proposal):
            runner.analyze_run(self.database, self.run_id)
        token = runner.status(self.database, self.run_id)["design_token"]
        directory = Path.cwd() / ".runs"
        directory.mkdir()
        self.database = self.database.rename(directory / "workflow.db")
        command = [sys.executable, runner.__file__]
        subprocess.run([*command, "approve", self.run_id, token, "--reviewer", "Alex"], check=True,
                       stdout=subprocess.PIPE)
        saved = json.loads(subprocess.check_output([*command, "status", self.run_id]))
        self.assertEqual(saved["phase"], "approved")
        self.assertEqual(saved["review"]["reviewer"], "Alex")
        self.assertEqual(saved["review"]["design_token"], token)
        with self.assertRaises(ValueError):
            runner.review_design(self.database, self.run_id, token, "Sam", "reject")

    def test_rejects_stale_token_and_allows_rejection_of_current_design(self):
        with patch("delivery.analysis.ask_codex", return_value=self.proposal):
            runner.analyze_run(self.database, self.run_id)
        previous = runner.status(self.database, self.run_id)["design_token"]
        revised = self.proposal | {"intent": "Count only successful redirects"}
        with sqlite3.connect(self.database) as db:
            db.execute("UPDATE analyses SET proposal = ?", (json.dumps(revised),))
        db.close()
        with self.assertRaisesRegex(ValueError, "token mismatch"):
            runner.review_design(self.database, self.run_id, previous, "Alex", "approve")
        current = runner.status(self.database, self.run_id)["design_token"]
        runner.review_design(self.database, self.run_id, current, "Alex", "reject")
        self.assertEqual(runner.status(self.database, self.run_id)["phase"], "rejected")
        with self.assertRaises(ValueError):
            runner.review_design(self.database, self.run_id, current, "Alex", "approve")

    def test_blocks_review_before_analysis_or_with_unresolved_questions(self):
        with self.assertRaises(ValueError):
            runner.review_design(self.database, self.run_id, "invalid", "Alex", "approve")
        self.proposal["open_questions"] = ["Which requests should count?"]
        with patch("delivery.analysis.ask_codex", return_value=self.proposal):
            runner.analyze_run(self.database, self.run_id)
        with self.assertRaises(ValueError):
            runner.review_design(self.database, self.run_id, "invalid", "Alex", "approve")

    def test_clarification_preserves_base_and_requires_fresh_analysis(self):
        initial = runner.status(self.database, self.run_id)
        ambiguous = self.proposal | {"open_questions": ["Which visits count?"]}
        with patch("delivery.analysis.ask_codex", return_value=ambiguous):
            runner.analyze_run(self.database, self.run_id)
        with self.assertRaises(ValueError):
            runner.clarify(self.database, self.run_id, "  ")
        runner.clarify(self.database, self.run_id, "Successful redirects only")
        intake = runner.status(self.database, self.run_id)
        self.assertEqual(intake["phase"], "intake")
        self.assertEqual(intake["base_commit"], initial["base_commit"])
        self.assertIn("Which visits count?", intake["requirement"])
        self.assertIn("Successful redirects only", intake["requirement"])
        self.assertNotIn("analysis", intake)
        with self.assertRaises(ValueError):
            runner.clarify(self.database, self.run_id, "Duplicate")
        with patch("delivery.analysis.ask_codex", return_value=self.proposal) as model:
            runner.analyze_run(self.database, self.run_id)
            self.assertEqual(model.call_args.args[2], intake["requirement"])
        self.assertEqual(runner.status(self.database, self.run_id)["phase"], "design_review")
