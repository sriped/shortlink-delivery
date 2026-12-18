# Shortlink Delivery

A URL shortener and a workflow for turning a requirement into a tested, reviewable change.

## Verify the service

From the repository root, use JDK 21 and Python 3.11 or later. The smoke test uses only the Python standard library.

```powershell
.\mvnw.cmd clean verify
python scripts/smoke.py
```

On macOS or Linux, use `./mvnw clean verify` and `python3 scripts/smoke.py`. With uv installed, `uv run --no-project scripts/smoke.py` also works.

The script starts the packaged service twice on temporary loopback ports using the same isolated SQLite file. It checks the [API contract](docs/short-link-api.md) and verifies that the original short path still resolves after restart. It inspects the redirect header without contacting the destination.

## Record a workflow requirement

Run these commands from the repository root with Python 3.11 or later. In PowerShell, capture the JSON result and use its ID to inspect the run in a separate process.

```powershell
$run = python -m delivery.runner start "Count successful redirects per short link" | ConvertFrom-Json
python -m delivery.runner status $run.run_id
```

Each run starts in the `intake` phase. Its ID, requirement, Git commit, and UTC creation time are saved in `.runs/workflow.db` in this checkout. The base commit records HEAD at intake and excludes uncommitted changes. Starting a run records the request for later design work.

Run the workflow tests with `python -m unittest delivery.test_intake`.

## Analyze a saved requirement

With the Codex CLI installed and authenticated, run `python -m delivery.runner analyze RUN_ID` from the repository root. Replace `RUN_ID` with the ID returned by `start`. This command sends the requirement and relevant source context to the configured Codex service. It uses a temporary read-only checkout of the recorded base commit.

Use `status RUN_ID` to inspect the saved intent, acceptance criteria, affected files, and open questions. Open questions set the phase to `clarification`. Otherwise the phase becomes `design_review`. Repeating analysis returns the saved proposal. A failed analysis leaves the run in intake for retry.

Run the offline tests with `python -m unittest discover -s delivery`. The analysis tests use simulated model responses and isolated Git repositories.
