"""Run release checks against a disposable checkout of one candidate SHA."""
import os
from pathlib import Path
import subprocess
import sys
from xml.etree import ElementTree

from .analysis import base_checkout


def run_checks(sha):
    checks = {"sha": sha, "build": "pending", "smoke": "pending"}
    stage = "build"
    try:
        with base_checkout(sha, disposable_changes=True) as (checkout, _):
            wrapper = [str(checkout / "mvnw.cmd")] if os.name == "nt" else ["sh", "./mvnw"]
            subprocess.run([*wrapper, "-B", "-ntp", "clean", "verify"], cwd=checkout,
                           stdout=sys.stderr, check=True, timeout=600)
            reports = (checkout / "target/surefire-reports").glob("TEST-*.xml")
            executed = 0
            for report in reports:
                suite = ElementTree.parse(report).getroot()
                executed += int(suite.attrib["tests"]) - int(suite.attrib.get("skipped", 0))
            if executed <= 0:
                raise ValueError("No executed tests in Maven reports")
            checks.update(build="passed", tests_run=executed)
            stage = "smoke"
            smoke = Path(__file__).resolve().parents[1] / "scripts/smoke.py"
            command = [sys.executable, str(smoke), "--build", str(checkout / "target")]
            if (checkout / "src/main/resources/db/002-redirect-count.sql").is_file():
                command.append("--analytics")
                checks["analytics"] = True
            subprocess.run(command, cwd=checkout,
                           stdout=sys.stderr, check=True, timeout=240)
            checks["smoke"] = "passed"
    except (OSError, subprocess.SubprocessError, ValueError, ElementTree.ParseError) as error:
        checks[stage] = "failed"
        checks["error"] = type(error).__name__
    return checks
