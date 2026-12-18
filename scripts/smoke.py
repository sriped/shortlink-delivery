"""Exercise the packaged shortener across two JVMs using one temporary database."""
import argparse
from contextlib import closing, contextmanager
from http.client import HTTPConnection
import json
from pathlib import Path
import re
import subprocess
import tempfile
import time


@contextmanager
def running_service(jar, workspace):
    log = workspace / "startup.log"
    command = ["java", "-jar", str(jar), "--server.port=0", "--server.address=127.0.0.1",
               f"--shortlink.database={workspace / 'smoke.db'}"]
    with log.open("w") as output:
        process = subprocess.Popen(command, cwd=workspace, stdout=output, stderr=subprocess.STDOUT)
    try:
        deadline = time.monotonic() + 60
        while process.poll() is None and time.monotonic() < deadline:
            startup = log.read_text(errors="replace")
            port = re.search(r"Tomcat started on port (\d+)", startup)
            if port and "Started ShortlinkApplication" in startup:
                yield int(port.group(1))
                return
            time.sleep(0.2)
        raise RuntimeError("Service failed to start:\n" + log.read_text(errors="replace")[-2000:])
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def request(port, method, path, expected, payload=None):
    with closing(HTTPConnection("127.0.0.1", port, timeout=10)) as client:
        body = json.dumps(payload) if payload is not None else None
        client.request(method, path, body, {"Content-Type": "application/json"})
        response = client.getresponse()
        data = response.read()
        if response.status != expected:
            raise AssertionError(f"{method} {path} expected {expected}, got {response.status}")
        return response.getheader("Location"), data


def check_redirect(port, path, target):
    location, _ = request(port, "GET", path, 302)
    if location != target:
        raise AssertionError(f"Expected redirect to {target}, got {location}")


def check_count(port, path, expected):
    _, data = request(port, "GET", path, 200)
    if json.loads(data) != {"clicks": expected}:
        raise AssertionError(f"Expected {expected} clicks, got {data!r}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path(__file__).resolve().parents[1] / "target")
    parser.add_argument("--analytics", action="store_true", help="Also verify persistent redirect counts")
    args = parser.parse_args()
    build = args.build.resolve()
    jars = list(build.glob("shortlink-delivery-*.jar"))
    if len(jars) != 1:
        raise SystemExit("Expected one packaged service. Run the Maven wrapper with clean verify.")
    target = "https://example.org/guide?chapter=2&next=a%2Fb#intro"
    with tempfile.TemporaryDirectory() as directory:
        workspace = Path(directory)
        with running_service(jars[0], workspace) as port:
            path, body = request(port, "POST", "/links", 201, {"url": target})
            receipt = json.loads(body)
            if not receipt["code"] or path != "/" + receipt["code"] or path != receipt["path"]:
                raise AssertionError("The code, path and Location header disagree")
            stats_path = "/links" + path + "/stats"
            if args.analytics:
                check_count(port, stats_path, 0)
                request(port, "HEAD", path, 405)
            check_redirect(port, path, target)
            if args.analytics:
                check_count(port, stats_path, 1)
            request(port, "POST", "/links", 400, {"url": "/relative"})
            request(port, "GET", "/unknown-code", 404)
            print("PASS: create, redirect, invalid URL and unknown code")
        with running_service(jars[0], workspace) as port:
            check_redirect(port, path, target)
            if args.analytics:
                check_count(port, stats_path, 2)
                print("PASS: redirect totals persisted across restart")
            print("PASS: original short path redirects to the exact destination after restart")


if __name__ == "__main__":
    main()
