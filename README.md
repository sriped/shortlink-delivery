# Shortlink Delivery

A URL shortener and a workflow for turning a requirement into a tested, reviewable change.

Start with the [engineering review](docs/review.md) for the architecture, evidence and limits. See the [HTTP contract](docs/short-link-api.md) for Postman examples.

## Run the reviewer suite

From the root of a full clone with tags, use `python -m delivery.verify` (Python 3.11+, JDK 21 and Git). The Maven wrapper downloads dependencies on the first run. No model key or Codex session is needed. The command checks the workflow tests, builds committed HEAD in a temporary checkout, runs the HTTP restart checks, then replays all four fixtures. It writes local run records and candidate refs. GitHub Actions runs the same command on pushes and pull requests.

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

## Review a proposed design

Run `python -m delivery.runner status RUN_ID` and read the proposal. A run in `design_review` includes a `design_token` tied to its ID, requirement, base commit, and analysis. After reviewing those details, use the token you inspected and choose one decision.

```powershell
python -m delivery.runner approve RUN_ID DESIGN_TOKEN --reviewer "Your name"
python -m delivery.runner reject RUN_ID DESIGN_TOKEN --reviewer "Your name"
```

A changed proposal invalidates the old token. Intake and clarification runs cannot be approved. The first decision is final for this run. Use `status` to see the decision, reviewer, token, and UTC timestamp. The reviewer name is self-reported. Approval records readiness for implementation. It does not start a coding agent.

## Generate implementation and test proposals

After design approval, run `uv run python -m delivery.runner execute RUN_ID`. This starts two read-only Codex CLI sessions and sends the approved requirement, design, and relevant source context to the configured service. Each session reads a separate temporary Git worktree at the saved base commit.

The implementation worker proposes production Java and new SQL migrations. The test worker proposes Java tests. The runner checks their paths, waits for both workers, and stores the proposed file contents in SQLite with the design token. Use `uv run python -m delivery.runner status RUN_ID` to see the review decision and each worker's paths or failure type.

Successful runs stop at `ready_for_integration`. A failed worker blocks integration and sets `execution_failed`. A second execution of the same run is refused. The proposals still require integration, compilation, and test execution. If the process is forcibly terminated during execution, the run can remain in `executing`. Start a fresh run and review its proposal before retrying.

## Inspect an integrated candidate

Run `uv run python -m delivery.runner integrate RUN_ID` when both workers finish. The runner rechecks each proposal against the approved design and its file scope, stages the files in a disposable worktree, and saves a local candidate under `refs/delivery/candidates/RUN_ID`. The JSON result includes the candidate SHA, changed paths, and diff summary.

Use `git show refs/delivery/candidates/RUN_ID` to review the changes. The candidate starts at the original base commit and leaves the current branch and index intact. Repeating integration returns the same candidate.

## Verify and review a release

Inspect the local candidate before running its code. Use `uv run python -m delivery.runner verify RUN_ID` in a trusted build environment with Java 21. The command checks out the candidate SHA in a temporary worktree, runs Maven clean verify, counts executed tests, and runs the packaged HTTP restart smoke test. Builds run with the local user's permissions. Build logs go to stderr.

Use `status RUN_ID` to inspect the SHA, file summary, verification time and results. A failed check sets `verification_failed` and blocks approval. You can retry verification after correcting an environment failure. Passing both checks opens `release_review` with a token specific to the candidate, approved design and recorded evidence.

After inspecting the diff and results, run `uv run python -m delivery.runner approve RUN_ID RELEASE_TOKEN --reviewer "Your name"` or substitute `reject`. This records the final decision locally. Merging and deployment are separate actions.

## Replay the greenfield scenario

In a clone with full Git history and tags, run `uv run python -m delivery.greenfield`. This offline walkthrough starts at the [storage-only baseline](https://github.com/sriped/shortlink-delivery/commit/ebe5436). The requirement is to create short links and redirect visitors after the service restarts.

1. The fixture supplies a design and records an automated design decision as `fixture-reviewer`. No Codex login is needed.
2. Two workers independently retrieve the implementation and test files from `core-v1`. The runner checks file scope, joins the changes in a detached worktree, and compares the entire resulting source tree with that tag.
3. The candidate must pass Maven verification and the HTTP restart smoke test before reaching release review. The command leaves the final decision to the reviewer.

The [recorded run](evidence/greenfield.json) passed 23 Java tests and the restart check. It used simulated model responses and real Git operations, SQLite storage, and JVMs. Inspect the [historical source changes](https://github.com/sriped/shortlink-delivery/compare/ebe5436...core-v1) or use `git show refs/delivery/candidates/RUN_ID` with your own run ID. Each replay gets a new local candidate SHA, timestamps, and review tokens.

## Check redirect totals

After creating a link, use `GET /links/{code}/stats` to read its [click total](docs/redirect-analytics.md). Run `uv run python scripts/smoke.py --analytics` after packaging to check that HEAD leaves the count alone and that GET totals survive a service restart. The default smoke test also supports older releases that predate analytics.

## Replay the brownfield analytics change

Run `uv run python -m delivery.brownfield` from a full clone. The offline fixture starts with `core-v1` and supplies the source and test changes from the [analytics implementation](https://github.com/sriped/shortlink-delivery/compare/core-v1...86785a0). The runner reconstructs and builds a candidate, verifies the version-one migration and concurrent counting tests, and checks totals across two service processes. The [recorded run](evidence/brownfield.json) identifies the simulated inputs, automated design approval, changed paths, and verification result.

## Resolve an ambiguous requirement

When analysis returns `clarification`, inspect the open questions. For example, "Old links should stop working" leaves the deadline and existing links unspecified. Run `uv run python -m delivery.runner clarify RUN_ID "Use optional UTC deadlines. Existing links never expire."` and then run `analyze RUN_ID` again. The recorded question and answer travel with the original requirement and base revision. Approval stays blocked until analysis has resolved all open questions.

## Change a requirement before release

Run `uv run python -m delivery.runner revise RUN_ID "Complete replacement requirement"` and use the returned **new run ID** for fresh analysis. The original run becomes `superseded`. Its status retains the previous design, candidate and evidence for inspection. The new run retains the original Git base and links back to its predecessor. It must pass analysis, approval, parallel execution and verification again. Tokens from either earlier gate cannot authorize the revised work.

## Replay a changing expiration policy

Run `uv run python -m delivery.ambiguous` to reproduce the [two recorded candidates](evidence/ambiguous.json). The first simulated clarification chooses 404 for expired links. The fixture adjusts both the implementation and its deadline test to exercise that policy. A revised requirement switches to 410, invalidates the earlier release token and repeats both workers and all checks. Each candidate runs real Maven and HTTP tests against the same analytics baseline. The final run pauses for a release decision.

## Repair a failed run

Use `python -m delivery.runner repair RUN_ID` after worker or verification failure. Each invocation spends one of two repair attempts on fresh proposals against the approved base. Both workers receive the latest failure stage, affected paths and available error types. Prior snapshots stay in SQLite, and failed candidates remain under `refs/delivery/failed/RUN_ID/ATTEMPT`. After a successful repair run `integrate` and `verify` again. Rechecking an unchanged candidate for an infrastructure failure does not regenerate code or spend a repair attempt.

## Stop failed or interrupted work

Run `python -m delivery.runner rollback RUN_ID` to close a failed run or cancel publication of an interrupted worker batch. An in-flight process may finish, but the runner rejects late results. A failed candidate is archived under `refs/delivery/abandoned/RUN_ID` and its local candidate ref is restored to the saved base only if the SHA still matches. The terminal `rolled_back` status includes the previous failure. The working branch, uncommitted files and deployed databases stay untouched. After two unsuccessful repairs, inspect the evidence and roll back before starting fresh.

## Model availability and file policy

An unavailable analysis process leaves the run in `analysis_blocked` with retry instructions. Check Git, CLI installation, connectivity and `codex login status`, then repeat `analyze` with the same ID. Invalid structured output cannot open a review. Neither worker can overwrite an existing SQL migration, change build configuration or submit the other worker's Java files. Path checks restrict writes, but Java tests and builds execute code. Use an isolated machine without production credentials for untrusted changes.

## Inspect a decision history

`python -m delivery.runner replay RUN_ID` verifies the SHA-256 chain and compares the final snapshot with current status. Each transition records its UTC time, sequence and state in the same SQLite transaction. Replay reads the stored evidence without contacting a model or rerunning a build. Older databases only have history from their first audited transition. The chain detects accidental corruption. Anyone with database write access can recompute it, so keep a trusted copy of the final digest for independent comparison. Treat the local database as private.

## Measure recovery

`python -m delivery.recovery` deliberately submits a forbidden build file from the test worker, then retries with the historical test proposal. The [recorded drill](evidence/recovery.json) measures actual checks with simulated worker responses. Use `python -m delivery.runner metrics RUN_ID` for one run. Observed time spans the first and last recorded events, including any time waiting for a reviewer. Recovery time runs from the first failure to verified release review. Missing recovery or release decisions appear as `null`. These measurements describe one local exercise and do not estimate production reliability.
