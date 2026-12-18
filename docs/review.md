# Engineering review

The Java service creates persistent short links, counts successful redirects and enforces optional expiry. The Python runner takes a requirement through two decisions. A design reviewer authorizes the proposed work. A release reviewer decides whether to accept a particular tested commit. Acceptance records a local decision. It leaves merging and deployment to the operator.

The [GitHub Actions run for f2cc10f](https://github.com/sriped/shortlink-delivery/actions/runs/50391372242) passed the reviewer suite on Ubuntu using Java 21 and Python 3.12.

## What to inspect

Run `python -m delivery.verify` from a full clone. Each scenario substitutes deterministic model responses and a fixture design reviewer. The runner still creates real worktrees and Git objects, applies file restrictions, builds the application and tests against SQLite over HTTP. All scenarios stop for release review.

| Scenario | Expected observation | Saved evidence |
| --- | --- | --- |
| [Create and redirect](../delivery/greenfield.py) | Exact destination survives restart. The baseline already contains storage and project scaffolding. | [23 tests](../evidence/greenfield.json) |
| [Add statistics](../delivery/brownfield.py) | Old links migrate with a zero count. Concurrent redirects increment the right code. | [Analytics run](../evidence/brownfield.json) |
| [Clarify and revise](../delivery/ambiguous.py) | A 404 policy passes its checks. Switching to 410 supersedes that candidate and blocks the old approval. | [Two candidates](../evidence/ambiguous.json) |
| [Recover from a policy failure](../delivery/recovery.py) | The test worker proposes a build file. Validation blocks integration, then one repair reaches review. | [Timing and transitions](../evidence/recovery.json) |

The recorded candidate IDs refer to local Git objects. To inspect a fresh result run `python -m delivery.recovery`, copy the returned run ID and use `git show refs/delivery/candidates/RUN_ID`. `python -m delivery.runner replay RUN_ID` prints the evidence in order. `python -m delivery.runner metrics RUN_ID` summarizes that run.

## How work moves through the runner

```mermaid
flowchart TD
    A[Requirement and base SHA] --> B[Read-only analysis]
    B -->|Open question| C[Clarification]
    C --> B
    B --> D{Design decision}
    D -->|Approve| E[Implementation worker]
    D -->|Approve| F[Test worker]
    E --> G[Validate both proposals]
    F --> G
    G --> H[Local candidate commit]
    H --> I[Maven and HTTP restart checks]
    I -->|Pass| J{Release decision}
    G -->|Failure| K[Repair or roll back]
    I -->|Failure| K
    K -->|Retry both workers| E
    K -->|Retry both workers| F
    J --> L[Record acceptance or rejection]
```

- **Isolation.** Workers read separate worktrees at the saved revision. The integration step checks the approved design token, validates paths again and compares staged paths with the proposals. It never switches the user's branch.
- **Persistence.** SQLite holds workflow state, worker results and hash-linked snapshots. The service uses a separate database. A revision gets a new run ID and retains its original Git base.
- **Recovery.** Two repairs are available per run. Rechecking an unchanged candidate after an environment problem is separate. Rollback retires the run and preserves failed work. It cannot undo a deployed migration.
- **Release.** The release token binds the approved design, candidate SHA and verification evidence. The runner checks the local candidate ref again before recording a decision.

## Limits and next steps

These exercises test orchestration with controlled inputs. They do not measure live model quality, cost or availability. Live analysis and worker requests send source context to the configured Codex service. Use only repositories approved for that service. Reviewer names are self-reported. Before shared use, authenticate reviewers, isolate builds from secrets and retain audit digests outside the workflow database.

The service is a local demonstration. Statistics are accessible to anyone who knows a code. Before public deployment, add access controls, rate limits and abuse reporting. SQLite serializes writers, so measure contention before increasing traffic.
