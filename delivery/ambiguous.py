"""Show how a changed expiry decision invalidates a release candidate."""
from contextlib import chdir
import json
from pathlib import Path
from unittest.mock import patch

from . import runner
from .analysis import base_checkout
from .greenfield import complete


def design(status):
    return {
        "intent": "Expire links at an optional UTC instant, preserving existing links.",
        "acceptance_criteria": [
            "Reject deadlines in the past.",
            f"Return {status} at and after expiry without counting a click.",
            "Count successful redirects before expiry."
        ],
        "impacted_files": [
            "src/main/java/io/github/sriped/shortlink/ShortLinkController.java",
            "src/main/java/io/github/sriped/shortlink/ShortLinkRepository.java",
        ],
        "open_questions": [],
    }


def initial_rule(path, content):
    if path.endswith("ShortLinkController.java"):
        return content.replace("HttpStatus.GONE", "HttpStatus.NOT_FOUND")
    if path.endswith("LinkExpiryTest.java"):
        return content.replace("status().isGone()", "status().isNotFound()")
    return content


def main():
    database = Path.cwd() / ".runs/workflow.db"
    with base_checkout("analytics-v1") as (initial, _), chdir(initial):
        run_id = runner.start(database, "Old links should stop working.")
    unclear = design(404) | {
        "intent": "Determine when to stop redirecting.",
        "acceptance_criteria": ["Expired links stop redirecting."],
        "open_questions": ["Who sets expiry, how are legacy links handled, and what status is returned?"],
    }
    with patch("delivery.analysis.ask_codex", return_value=unclear):
        runner.analyze_run(database, run_id)
    pending = runner.status(database, run_id)
    if pending["phase"] != "clarification":
        raise RuntimeError("Clarification gate was missed")
    runner.clarify(database, run_id, "Optional UTC deadline, legacy links stay valid, expiry returns 404.")
    first = complete(database, run_id, "2ffc13c", design(404), initial_rule)
    new_id = runner.revise(database, run_id, "Optional UTC deadline, legacy links stay valid, expiry returns 410.")
    try:
        runner.review_design(database, run_id, first["run"]["release_token"], "fixture-reviewer", "approve")
    except ValueError:
        if runner.status(database, run_id)["phase"] != "superseded":
            raise
    else:
        raise RuntimeError("Superseded release was approved")
    final = complete(database, new_id, "2ffc13c", design(410))
    print(json.dumps({
        "clarification": pending,
        "first_candidate": first,
        "stale_token_rejected": True,
        "revised_candidate": final,
    }, indent=2))


if __name__ == "__main__":
    main()
