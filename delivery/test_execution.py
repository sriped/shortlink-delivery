from contextlib import chdir, closing
import json
from pathlib import Path
import sqlite3
import tempfile
from threading import Barrier
import unittest
from unittest.mock import patch

from delivery import execution, runner


class ExecutionTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.enterContext(chdir(scratch.name))
        runner.git("init", "-q")
        runner.git("-c", "user.name=Test", "-c", "user.email=test@example.org",
                   "-c", "commit.gpgsign=false", "commit", "--allow-empty", "-qm", "Base")
        self.db = Path.cwd() / ".runs" / "workflow.db"
        self.run_id = runner.start(self.db, "Add a health endpoint")
        self.proposal = {"intent": "Report health", "acceptance_criteria": ["GET /health returns 200"],
                         "impacted_files": [], "open_questions": []}

    def review(self, decision):
        with patch("delivery.analysis.ask_codex", return_value=self.proposal):
            runner.analyze_run(self.db, self.run_id)
        token = runner.status(self.db, self.run_id)["design_token"]
        runner.review_design(self.db, self.run_id, token, "Test reviewer", decision)

    def test_parallel_isolation_and_persisted_outputs(self):
        self.review("approve")
        baseline = runner.git("rev-parse", "HEAD")
        rendezvous = Barrier(2, timeout=15)
        locations = set()

        def respond(checkout, scratch, schema, prompt):
            self.assertIn("GET /health returns 200", prompt)
            self.assertEqual(runner.git("-C", str(checkout), "rev-parse", "HEAD"), baseline)
            locations.add(checkout)
            rendezvous.wait()
            path = "src/test/java/HealthTest.java" if "role is tests" in prompt else "src/main/java/Health.java"
            return {"files": [{"path": path, "content": "class Example {}"}]}

        with patch("delivery.execution.request_json", side_effect=respond):
            self.assertTrue(runner.execute_run(self.db, self.run_id))
        self.assertEqual(len(locations), 2)
        self.assertFalse(any(path.exists() for path in locations))
        self.assertFalse(Path("src").exists())
        saved = runner.status(self.db, self.run_id)
        self.assertEqual(saved["phase"], "ready_for_integration")
        self.assertEqual(saved["workers"]["tests"]["paths"], ["src/test/java/HealthTest.java"])
        with closing(sqlite3.connect(self.db)) as db:
            rows = db.execute("SELECT design_token, result FROM worker_results").fetchall()
        self.assertEqual(len(rows), 2)
        for token, result in rows:
            self.assertEqual(token, saved["review"]["design_token"])
            self.assertIn("class Example {}", json.loads(result)["files"].values())
        with self.assertRaises(ValueError):
            runner.execute_run(self.db, self.run_id)

    def test_unapproved_and_rejected_runs_cannot_launch_workers(self):
        with patch("delivery.execution.collect") as workers:
            with self.assertRaises(ValueError):
                runner.execute_run(self.db, self.run_id)
            self.review("reject")
            with self.assertRaises(ValueError):
                runner.execute_run(self.db, self.run_id)
            workers.assert_not_called()

    def test_failed_worker_blocks_integration(self):
        self.review("approve")

        def respond(checkout, scratch, schema, prompt):
            if "role is tests" in prompt:
                raise RuntimeError("Simulated outage")
            return {"files": [{"path": "src/main/java/Health.java", "content": "class Health {}"}]}

        with patch("delivery.execution.request_json", side_effect=respond):
            self.assertFalse(runner.execute_run(self.db, self.run_id))
        saved = runner.status(self.db, self.run_id)
        self.assertEqual(saved["phase"], "execution_failed")
        self.assertIn("error", saved["workers"]["tests"])
        self.assertIn("paths", saved["workers"]["implementation"])

    def test_scopes_and_paths(self):
        for role, name in [("tests", "src/main/java/Bad.java"), ("implementation", "src/test/java/Bad.java"),
                           ("tests", "src/test/java/../../Bad.java"), ("implementation", "pom.xml"),
                           ("implementation", "src/main/java/CON.java")]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                execution.validate_files(role, Path.cwd(), {"files": [{"path": name, "content": "x"}]})

    def prepare_proposals(self):
        self.review("approve")
        proposals = {
            "implementation": {"files": {"src/main/java/Health.java": "class Health {}"}},
            "tests": {"files": {"src/test/java/HealthTest.java": "class HealthTest {}"}},
        }
        with patch("delivery.execution.collect", return_value=(proposals, True)):
            runner.execute_run(self.db, self.run_id)

    def test_candidate_is_pinned_and_does_not_change_the_working_branch(self):
        self.prepare_proposals()
        original = runner.git("rev-parse", "HEAD")
        runner.integrate(self.db, self.run_id)
        saved = runner.status(self.db, self.run_id)
        self.assertEqual(saved["phase"], "candidate_ready")
        sha = saved["candidate"]["sha"]
        self.assertEqual(runner.git("rev-parse", sha + "^"), original)
        self.assertEqual(runner.git("rev-parse", "HEAD"), original)
        self.assertEqual(runner.git("show", sha + ":src/main/java/Health.java"), "class Health {}")
        self.assertEqual(runner.git("show", sha + ":src/test/java/HealthTest.java"), "class HealthTest {}")
        self.assertFalse(Path("src").exists())
        runner.integrate(self.db, self.run_id)
        self.assertEqual(runner.git("rev-parse", "refs/delivery/candidates/" + self.run_id), sha)

    def test_integration_refuses_stale_worker_output(self):
        self.prepare_proposals()
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE worker_results SET design_token = 'stale' WHERE role = 'tests'")
        with self.assertRaisesRegex(ValueError, "different design"):
            runner.integrate(self.db, self.run_id)
        self.assertEqual(runner.status(self.db, self.run_id)["phase"], "ready_for_integration")
