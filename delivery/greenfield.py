"""Offline greenfield walkthrough with historical proposals and real verification."""
from contextlib import chdir
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

from . import runner
from .analysis import base_checkout


BASE = "ebe54363bca83f95f76a6d32a1440d51f4c50130"
REQUIREMENT = "Create persistent short links and redirect visitors to the original URL."
DESIGN = {
    "intent": "Expose the existing SQLite link repository over HTTP.",
    "acceptance_criteria": [
        "POST /links returns a matching path and Location header, or 400 for invalid destinations.",
        "Retry collisions up to five times without overwriting a link.",
        "GET returns 302 with the exact saved destination after restart, or 404 for unknown codes.",
    ],
    "impacted_files": ["src/main/java/io/github/sriped/shortlink/ShortLinkRepository.java"],
    "open_questions": [],
}


def replay(base, target, requirement, design):
    root = Path(runner.git("rev-parse", "--show-toplevel"))
    database = root / ".runs/workflow.db"
    with base_checkout(base) as (initial, _), chdir(initial):
        run_id = runner.start(database, requirement)
    report = complete(database, run_id, target, design)
    print(json.dumps(report, indent=2))


def complete(database, run_id, target, design, transform=None, *, inject_failure=False):
    base = runner.status(database, run_id)["base_commit"]
    fixture = runner.git("rev-parse", target + "^{commit}")
    paths = runner.git("diff", "--name-only", base, fixture, "--", "src").splitlines()

    def historical_response(checkout, scratch, schema, prompt):
        prefix = "src/test/" if "role is tests" in prompt else "src/main/"
        files = []
        for path in paths:
            if path.startswith(prefix):
                content = subprocess.check_output(["git", "show", f"{fixture}:{path}"], encoding="utf-8")
                if transform:
                    content = transform(path, content)
                files.append({"path": path, "content": content})
        return {"files": files}

    print(f"Offline fixture run {run_id}", file=sys.stderr)
    with patch("delivery.analysis.ask_codex", return_value=design):
        runner.analyze_run(database, run_id)
    design = runner.status(database, run_id)
    runner.review_design(database, run_id, design["design_token"], "fixture-reviewer", "approve")
    if inject_failure:
        def invalid_response(checkout, scratch, schema, prompt):
            if "role is tests" in prompt:
                return {"files": [{"path": "pom.xml", "content": "outside test scope"}]}
            return historical_response(checkout, scratch, schema, prompt)

        with patch("delivery.execution.request_json", side_effect=invalid_response):
            if runner.execute_run(database, run_id):
                raise RuntimeError("Invalid test proposal accepted")
        failure = runner.status(database, run_id)["workers"]
        if failure["tests"].get("error") != "ValueError" or "paths" not in failure["implementation"]:
            raise RuntimeError("Unexpected failure during policy drill")
    with patch("delivery.execution.request_json", side_effect=historical_response):
        if not runner.execute_run(database, run_id, repairing=inject_failure):
            raise RuntimeError("Worker failed. Check the run status.")
    runner.integrate(database, run_id)
    candidate = runner.status(database, run_id)["candidate"]
    if not transform and runner.git("diff", "--name-only", fixture, candidate["sha"], "--", "src"):
        raise RuntimeError("Integrated sources differ from the historical source")
    if not runner.verify_candidate(database, run_id):
        raise RuntimeError("Candidate failed verification")
    result = runner.status(database, run_id)
    return {
        "mode": "historical fixture with simulated Codex responses",
        "source_revision": fixture,
        "source_matches_fixture": transform is None,
        "run": result,
    }


if __name__ == "__main__":
    replay(BASE, "core-v1", REQUIREMENT, DESIGN)
