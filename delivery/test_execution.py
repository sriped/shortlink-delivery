from contextlib import chdir, closing
import json
from pathlib import Path
import sqlite3
import tempfile
from threading import Barrier
import unittest
from unittest.mock import patch

from delivery import audit, execution, runner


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

    def test_repair_passes_feedback_and_enforces_budget(self):
        self.prepare_proposals()
        runner.integrate(self.db, self.run_id)
        sha = runner.status(self.db, self.run_id)["candidate"]["sha"]
        checks = {"sha": sha, "build": "failed", "smoke": "pending"}
        with patch("delivery.verification.run_checks", return_value=checks):
            self.assertFalse(runner.verify_candidate(self.db, self.run_id))
        failure = {"tests": {"error": "ValueError"}}
        with patch("delivery.execution.collect", return_value=(failure, False)) as worker:
            self.assertFalse(runner.execute_run(self.db, self.run_id, repairing=True))
            retry = worker.call_args.args[0]
            self.assertEqual(retry["repairs"][0]["verification"]["build"], "failed")
            self.assertNotIn("candidate", retry)
            self.assertEqual(runner.git("rev-parse", f"refs/delivery/failed/{self.run_id}/1"), sha)
            self.assertFalse(runner.execute_run(self.db, self.run_id, repairing=True))
            with self.assertRaisesRegex(ValueError, "budget"):
                runner.execute_run(self.db, self.run_id, repairing=True)
            self.assertEqual(worker.call_count, 2)
        runner.rollback(self.db, self.run_id)
        summary = audit.metrics(runner.replay(self.db, self.run_id))
        self.assertEqual(summary["worker_batches"], 3)
        self.assertEqual(summary["failures"], 3)
        self.assertEqual(summary["repairs"], 2)
        self.assertEqual(summary["rollbacks"], 1)
        self.assertIsNone(summary["seconds_from_first_failure_to_verified"])
        self.assertIsNone(summary["release_decision"])

    def test_rollback_preserves_evidence_and_user_files(self):
        self.prepare_proposals()
        runner.integrate(self.db, self.run_id)
        ref = "refs/delivery/candidates/" + self.run_id
        sha = runner.git("rev-parse", ref)
        base = runner.git("rev-parse", "HEAD")
        checks = {"sha": sha, "build": "passed", "smoke": "failed"}
        with patch("delivery.verification.run_checks", return_value=checks):
            self.assertFalse(runner.verify_candidate(self.db, self.run_id))
        Path("notes").write_text("keep me")
        runner.rollback(self.db, self.run_id)
        after = runner.status(self.db, self.run_id)
        self.assertEqual(after["phase"], "rolled_back")
        self.assertEqual(after["previous_state"]["verification"]["smoke"], "failed")
        self.assertEqual(runner.git("rev-parse", ref), base)
        self.assertEqual(runner.git("rev-parse", "refs/delivery/abandoned/" + self.run_id), sha)
        self.assertEqual(runner.git("rev-parse", "HEAD"), base)
        self.assertEqual(Path("notes").read_text(), "keep me")
        with self.assertRaises(ValueError):
            runner.execute_run(self.db, self.run_id, repairing=True)
        with self.assertRaises(ValueError):
            runner.verify_candidate(self.db, self.run_id)

    def test_workers_cannot_rewrite_existing_migrations(self):
        migration = Path("src/main/resources/db/001-init.sql")
        migration.parent.mkdir(parents=True)
        migration.write_text("SELECT 1;")
        proposal = {"files": [{"path": migration.as_posix(), "content": "SELECT 2;"}]}
        with self.assertRaisesRegex(ValueError, "scope"):
            execution.validate_files("implementation", Path.cwd(), proposal)
        self.assertEqual(migration.read_text(), "SELECT 1;")

    def test_replay_verifies_history_and_detects_an_edited_event(self):
        self.prepare_proposals()
        runner.integrate(self.db, self.run_id)
        events = runner.replay(self.db, self.run_id)
        self.assertEqual([event["state"]["phase"] for event in events],
                         ["intake", "design_review", "approved", "executing",
                          "ready_for_integration", "candidate_ready"])
        self.assertEqual(events[-1]["state"], runner.status(self.db, self.run_id))
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE events SET payload = '{}' WHERE sequence = 2")
        with self.assertRaisesRegex(ValueError, "chain"):
            runner.replay(self.db, self.run_id)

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

    def test_release_requires_successful_checks_and_the_release_token(self):
        self.prepare_proposals()
        runner.integrate(self.db, self.run_id)
        saved = runner.status(self.db, self.run_id)
        sha = saved["candidate"]["sha"]
        design = saved["review"]["design_token"]
        with self.assertRaises(ValueError):
            runner.review_design(self.db, self.run_id, design, "Test reviewer", "approve")
        for build, smoke in [("failed", "pending"), ("passed", "failed")]:
            evidence = {"sha": sha, "build": build, "smoke": smoke}
            with patch("delivery.verification.run_checks", return_value=evidence):
                self.assertFalse(runner.verify_candidate(self.db, self.run_id))
            failure = runner.status(self.db, self.run_id)
            self.assertEqual(failure["phase"], "verification_failed")
            self.assertNotIn("release_token", failure)

        evidence = {"sha": sha, "build": "passed", "smoke": "passed", "tests_run": 3}
        with patch("delivery.verification.run_checks", return_value=evidence) as checks:
            self.assertTrue(runner.verify_candidate(self.db, self.run_id))
            checks.assert_called_once_with(sha)
        reviewed = runner.status(self.db, self.run_id)
        self.assertEqual(reviewed["phase"], "release_review")
        with self.assertRaisesRegex(ValueError, "Release token mismatch"):
            runner.review_design(self.db, self.run_id, design, "Test reviewer", "approve")
        runner.review_design(self.db, self.run_id, reviewed["release_token"], "Test reviewer", "approve")
        accepted = runner.status(self.db, self.run_id)
        self.assertEqual(accepted["phase"], "accepted")
        self.assertEqual(accepted["release_review"]["candidate_sha"], sha)
        self.assertEqual(accepted["review"]["design_token"], design)

    def test_release_rejection_is_final(self):
        self.prepare_proposals()
        runner.integrate(self.db, self.run_id)
        sha = runner.status(self.db, self.run_id)["candidate"]["sha"]
        evidence = {"sha": sha, "build": "passed", "smoke": "passed", "tests_run": 1}
        with patch("delivery.verification.run_checks", return_value=evidence):
            runner.verify_candidate(self.db, self.run_id)
        token = runner.status(self.db, self.run_id)["release_token"]
        runner.review_design(self.db, self.run_id, token, "Test reviewer", "reject")
        self.assertEqual(runner.status(self.db, self.run_id)["phase"], "release_rejected")
        with self.assertRaises(ValueError):
            runner.review_design(self.db, self.run_id, token, "Test reviewer", "approve")

    def test_moved_candidate_reference_blocks_verification(self):
        self.prepare_proposals()
        runner.integrate(self.db, self.run_id)
        runner.git("update-ref", "refs/delivery/candidates/" + self.run_id, "HEAD")
        with self.assertRaisesRegex(ValueError, "reference changed"):
            runner.verify_candidate(self.db, self.run_id)

    def test_revision_supersedes_verified_release_and_requires_new_approval(self):
        self.prepare_proposals()
        runner.integrate(self.db, self.run_id)
        previous = runner.status(self.db, self.run_id)
        evidence = {"sha": previous["candidate"]["sha"], "build": "passed", "smoke": "passed"}
        with patch("delivery.verification.run_checks", return_value=evidence):
            runner.verify_candidate(self.db, self.run_id)
        ready = runner.status(self.db, self.run_id)
        replacement = runner.revise(self.db, self.run_id, "Report the database status too")
        old = runner.status(self.db, self.run_id)
        self.assertEqual(old["next_id"], replacement)
        self.assertEqual(old["previous_state"], ready)
        with self.assertRaises(ValueError):
            runner.review_design(self.db, self.run_id, ready["release_token"], "Reviewer", "approve")
        fresh = runner.status(self.db, replacement)
        self.assertEqual(fresh["previous_id"], self.run_id)
        self.assertEqual(fresh["base_commit"], ready["base_commit"])
        self.assertEqual(fresh["phase"], "intake")
        self.assertNotIn("verification", fresh)
        with patch("delivery.analysis.ask_codex", return_value=self.proposal):
            runner.analyze_run(self.db, replacement)
        with self.assertRaises(ValueError):
            runner.review_design(self.db, replacement, ready["review"]["design_token"], "Reviewer", "approve")
        with self.assertRaises(ValueError):
            runner.execute_run(self.db, replacement)
