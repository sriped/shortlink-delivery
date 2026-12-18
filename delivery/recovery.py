"""Offline policy failure followed by a valid worker retry."""
from contextlib import chdir
import json
from pathlib import Path

from . import audit, runner
from .analysis import base_checkout
from .greenfield import BASE, DESIGN, REQUIREMENT, complete


def main():
    database = Path.cwd() / ".runs/workflow.db"
    with base_checkout(BASE) as (initial, _), chdir(initial):
        run_id = runner.start(database, REQUIREMENT)
    report = complete(database, run_id, "core-v1", DESIGN, inject_failure=True)
    events = runner.replay(database, run_id)
    report["injected_failure"] = "Test worker proposed pom.xml outside its allowed scope"
    report["metrics"] = audit.metrics(events)
    report["transitions"] = [{"phase": e["state"]["phase"], "at": e["at"]} for e in events]
    report["final_digest"] = events[-1]["digest"]
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
