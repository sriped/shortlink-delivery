"""Run the reviewer suite from a full clone with no model credentials."""
import json
import subprocess
import sys

from . import runner
from .verification import run_checks


def main():
    for revision in ("core-v1", "analytics-v1", "86785a0", "2ffc13c"):
        runner.git("rev-parse", "--verify", revision + "^{commit}")
    subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "delivery"], check=True)
    current = run_checks(runner.git("rev-parse", "HEAD"))
    if current["build"] != "passed" or current["smoke"] != "passed":
        raise RuntimeError(f"Current application failed checks: {current}")
    print("HEAD", json.dumps(current), flush=True)
    for name in ("greenfield", "brownfield", "ambiguous", "recovery"):
        output = subprocess.check_output([sys.executable, "-m", "delivery." + name], text=True)
        report = json.loads(output)
        if name == "ambiguous":
            if not report["stale_token_rejected"]:
                raise RuntimeError("Superseded token accepted")
            report = report["revised_candidate"]
        if name == "recovery":
            metrics = report["metrics"]
            if metrics["repairs"] != 1 or metrics["seconds_from_first_failure_to_verified"] is None:
                raise RuntimeError("Recovery drill did not exercise a repair")
        if report["run"]["phase"] != "release_review" or not report["source_matches_fixture"]:
            raise RuntimeError(f"Unexpected final state for {name}")
        print(name, json.dumps(report["run"]["verification"]), flush=True)


if __name__ == "__main__":
    main()
