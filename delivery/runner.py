"""Record and inspect engineering requirements for the current Git checkout."""
import argparse
import hashlib
from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import subprocess
import uuid

if __package__:
    from . import audit
else:
    import audit  # Direct script invocation from a different repository.


def git(*arguments):
    return subprocess.check_output(["git", *arguments], text=True).strip()


@contextmanager
def transition(database, run_id):
    """Commit evidence and the state transition together."""
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        yield db
        if db.total_changes:
            audit.append(db, read_run(db, run_id))


def replay(database, run_id):
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        return audit.history(db, read_run(db, run_id))


def start(database, requirement):
    base_commit = git("rev-parse", "--verify", "HEAD^{commit}")
    run_id = uuid.uuid4().hex
    created_at = datetime.now(timezone.utc).isoformat()
    database.parent.mkdir(exist_ok=True)
    with transition(database, run_id) as db:
        db.execute("""
            CREATE TABLE IF NOT EXISTS runs (
                run_id TEXT PRIMARY KEY,
                requirement TEXT NOT NULL,
                base_commit TEXT NOT NULL,
                phase TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)
        db.execute("""
            INSERT INTO runs (run_id, requirement, base_commit, phase, created_at)
            VALUES (?, ?, ?, 'intake', ?)
        """, (run_id, requirement, base_commit, created_at))
    return run_id


def design_token(run):
    fields = ("run_id", "base_commit", "requirement", "analysis")
    payload = json.dumps({key: run[key] for key in fields}, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


REVIEW_PHASES = {"release_review", "accepted", "release_rejected"}
CHECKED_PHASES = REVIEW_PHASES | {"verification_failed"}
CANDIDATE_PHASES = CHECKED_PHASES | {"candidate_ready"}


def read_run(db, run_id):
    db.row_factory = sqlite3.Row
    record = db.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
    if record is None:
        raise LookupError(f"Unknown run ID: {run_id}")
    saved = dict(record)
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='repairs'").fetchone():
        history = [json.loads(row[0]) for row in db.execute(
            "SELECT feedback FROM repairs WHERE run_id = ? ORDER BY attempt", (run_id,))]
        if history:
            saved["repairs"] = history
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='revisions'").fetchone():
        parent = db.execute("SELECT previous_id FROM revisions WHERE next_id = ?", (run_id,)).fetchone()
        if parent:
            saved["previous_id"] = parent[0]
    if saved["phase"] == "rolled_back":
        record = db.execute("SELECT snapshot FROM rollbacks WHERE run_id = ?", (run_id,)).fetchone()
        saved["previous_state"] = json.loads(record[0])
        return saved
    if saved["phase"] == "superseded":
        revision = db.execute("SELECT * FROM revisions WHERE previous_id = ?", (run_id,)).fetchone()
        saved["next_id"] = revision["next_id"]
        saved["previous_state"] = json.loads(revision["snapshot"])
        return saved
    if saved["phase"] == "analysis_blocked":
        saved["action"] = "Check the Codex CLI, login and connectivity, then rerun analyze."
        return saved
    if saved["phase"] == "intake":
        return saved

    row = db.execute("SELECT proposal FROM analyses WHERE run_id = ?", (run_id,)).fetchone()
    if row is None:
        raise RuntimeError("Missing analysis for this run")
    saved["analysis"] = json.loads(row["proposal"])
    if saved["phase"] == "design_review":
        saved["design_token"] = design_token(saved)
    elif saved["phase"] != "clarification":
        review = db.execute("SELECT * FROM design_reviews WHERE run_id = ?", (run_id,)).fetchone()
        if review is None or review["design_token"] != design_token(saved):
            raise RuntimeError("Review does not match the saved design")
        saved["review"] = dict(review)
        if saved["phase"] in CANDIDATE_PHASES:
            row = db.execute("SELECT details FROM candidates WHERE run_id = ?", (run_id,)).fetchone()
            saved["candidate"] = json.loads(row["details"])
        if saved["phase"] in CHECKED_PHASES:
            row = db.execute("SELECT evidence FROM verifications WHERE run_id = ?", (run_id,)).fetchone()
            saved["verification"] = json.loads(row["evidence"])
            checks = saved["verification"]
            if checks["sha"] != saved["candidate"]["sha"]:
                raise RuntimeError("Verification belongs to a different candidate")
            if saved["phase"] in REVIEW_PHASES and (checks["build"] != "passed" or checks["smoke"] != "passed"):
                raise RuntimeError("Incomplete release checks")
            if saved["phase"] == "release_review":
                saved["release_token"] = release_token(saved)
            elif saved["phase"] in ("accepted", "release_rejected"):
                review = db.execute("SELECT * FROM release_reviews WHERE run_id = ?", (run_id,)).fetchone()
                if review is None or review["release_token"] != release_token(saved):
                    raise RuntimeError("Release decision does not match the verified candidate")
                saved["release_review"] = dict(review)
        if saved["phase"] in CANDIDATE_PHASES or saved["phase"] in ("ready_for_integration", "execution_failed"):
            saved["workers"] = {}
            for worker in db.execute("SELECT * FROM worker_results WHERE run_id = ?", (run_id,)):
                result = json.loads(worker["result"])
                saved["workers"][worker["role"]] = (
                    {"paths": sorted(result["files"])} if "files" in result else result
                )
    return saved


def status(database, run_id):
    if not database.is_file():
        raise LookupError(f"Unknown run ID: {run_id}")
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        return read_run(db, run_id)


def review_design(database, run_id, token, reviewer, decision):
    if decision not in ("approve", "reject") or not reviewer.strip():
        raise ValueError("A valid decision and reviewer name are required")
    if not database.is_file():
        raise LookupError(f"Unknown run ID: {run_id}")
    with transition(database, run_id) as db:
        # Serialize competing reviews before checking the current revision.
        run = read_run(db, run_id)
        if run["phase"] == "release_review":
            review_release(db, run, token, reviewer, decision)
            return
        if run["phase"] in CHECKED_PHASES:
            raise ValueError("Run is not awaiting release review")
        if run["phase"] != "design_review" or run["analysis"]["open_questions"]:
            raise ValueError("Run is not awaiting design review")
        if token != run["design_token"]:
            raise ValueError("Design token mismatch. Inspect the current proposal with status.")
        db.execute("""
            CREATE TABLE IF NOT EXISTS design_reviews (
                run_id TEXT PRIMARY KEY REFERENCES runs(run_id),
                design_token TEXT NOT NULL,
                reviewer TEXT NOT NULL,
                decision TEXT NOT NULL,
                reviewed_at TEXT NOT NULL
            )
        """)
        db.execute("""
            INSERT INTO design_reviews (run_id, design_token, reviewer, decision, reviewed_at)
            VALUES (?, ?, ?, ?, ?)
        """, (run_id, token, reviewer.strip(), decision, datetime.now(timezone.utc).isoformat()))
        phase = "approved" if decision == "approve" else "rejected"
        db.execute("UPDATE runs SET phase = ? WHERE run_id = ?", (phase, run_id))


def revise(database, run_id, requirement):
    """Retain the prior decision record and return a new intake on the same Git base."""
    if not requirement.strip():
        raise ValueError("A revised requirement is required")
    if not database.is_file():
        raise LookupError(f"Unknown run ID: {run_id}")
    with transition(database, run_id) as db:
        prior = read_run(db, run_id)
        if prior["phase"] in ("rolled_back", "executing", "accepted", "release_rejected", "rejected", "superseded"):
            raise ValueError("This run cannot be revised")
        if prior["requirement"] == requirement.strip():
            raise ValueError("The requirement did not change")
        db.execute("""CREATE TABLE IF NOT EXISTS revisions (
            previous_id TEXT PRIMARY KEY REFERENCES runs(run_id),
            next_id TEXT UNIQUE NOT NULL REFERENCES runs(run_id),
            snapshot TEXT NOT NULL
        )""")
        next_id = uuid.uuid4().hex
        db.execute("""INSERT INTO runs (run_id, requirement, base_commit, phase, created_at)
                      VALUES (?, ?, ?, 'intake', ?)""",
                   (next_id, requirement.strip(), prior["base_commit"], datetime.now(timezone.utc).isoformat()))
        db.execute("INSERT INTO revisions VALUES (?, ?, ?)", (run_id, next_id, json.dumps(prior)))
        db.execute("UPDATE runs SET phase = 'superseded' WHERE run_id = ?", (run_id,))
        audit.append(db, read_run(db, next_id))
        return next_id


def clarify(database, run_id, answer):
    if not answer.strip():
        raise ValueError("Provide a nonblank answer")
    if not database.is_file():
        raise LookupError(f"Unknown run ID: {run_id}")
    with transition(database, run_id) as db:
        run = read_run(db, run_id)
        if run["phase"] != "clarification":
            raise ValueError("Run has no outstanding clarification")
        questions = run["analysis"]["open_questions"]
        clarification = "\n".join(f"Question: {question}" for question in questions)
        requirement = run["requirement"] + "\n" + clarification + "\nAnswer: " + answer.strip()
        db.execute("DELETE FROM analyses WHERE run_id = ?", (run_id,))
        db.execute("UPDATE runs SET requirement = ?, phase = 'intake' WHERE run_id = ?",
                   (requirement, run_id))


def analyze_run(database, run_id):
    from delivery.analysis import analyze

    run = status(database, run_id)
    if run["phase"] not in ("intake", "analysis_blocked"):
        return
    try:
        proposal = analyze(run)
    except (RuntimeError, OSError, subprocess.SubprocessError) as error:
        with transition(database, run_id) as db:
            db.execute("UPDATE runs SET phase = 'analysis_blocked' WHERE run_id = ? AND phase = ? AND requirement = ?",
                       (run_id, run["phase"], run["requirement"]))
        raise RuntimeError("Analysis unavailable. Check Git, Codex login and connectivity, then retry analyze.") from error
    phase = "clarification" if proposal["open_questions"] else "design_review"
    with transition(database, run_id) as db:
        db.execute("CREATE TABLE IF NOT EXISTS analyses (run_id TEXT PRIMARY KEY, proposal TEXT NOT NULL)")
        updated = db.execute("UPDATE runs SET phase = ? WHERE run_id = ? AND phase = ? AND requirement = ?",
                             (phase, run_id, run["phase"], run["requirement"]))
        if updated.rowcount:
            db.execute("INSERT INTO analyses VALUES (?, ?)", (run_id, json.dumps(proposal)))


MAX_REPAIRS = 2


def rollback(database, run_id):
    """Retire failed work without switching the user's checkout."""
    with transition(database, run_id) as db:
        run = read_run(db, run_id)
        if run["phase"] not in ("execution_failed", "verification_failed", "executing"):
            raise ValueError("Rollback requires failed or interrupted work")
        db.execute("CREATE TABLE IF NOT EXISTS rollbacks (run_id TEXT PRIMARY KEY, snapshot TEXT)")
        db.execute("INSERT INTO rollbacks VALUES (?, ?)", (run_id, json.dumps(run)))
        db.execute("UPDATE runs SET phase = 'rolled_back' WHERE run_id = ?", (run_id,))
        if "candidate" in run:
            sha = run["candidate"]["sha"]
            git("update-ref", "refs/delivery/abandoned/" + run_id, sha)
            git("update-ref", "refs/delivery/candidates/" + run_id, run["base_commit"], sha)


def archive_failure(db, run):
    if run["phase"] not in ("execution_failed", "verification_failed"):
        raise ValueError("Repair requires a failed worker or failed checks")
    attempt = len(run.get("repairs", [])) + 1
    if attempt > MAX_REPAIRS:
        raise ValueError("Repair budget exhausted")
    db.execute("""CREATE TABLE IF NOT EXISTS repairs (
        run_id TEXT, attempt INTEGER, feedback TEXT, snapshot TEXT,
        PRIMARY KEY(run_id, attempt))""")
    run_id = run["run_id"]
    feedback = {"attempt": attempt, "phase": run["phase"], "workers": run["workers"]}
    if "verification" in run:
        feedback["verification"] = run["verification"]
        sha = run["candidate"]["sha"]
        git("update-ref", f"refs/delivery/failed/{run_id}/{attempt}", sha)
        git("update-ref", "refs/delivery/candidates/" + run_id, run["base_commit"], sha)
        db.execute("DELETE FROM verifications WHERE run_id = ?", (run_id,))
        db.execute("DELETE FROM candidates WHERE run_id = ?", (run_id,))
    db.execute("INSERT INTO repairs VALUES (?, ?, ?, ?)",
               (run_id, attempt, json.dumps(feedback), json.dumps(run)))
    db.execute("DELETE FROM worker_results WHERE run_id = ?", (run_id,))


def execute_run(database, run_id, repairing=False):
    from delivery.execution import collect

    if not database.is_file():
        raise LookupError(f"Unknown run ID: {run_id}")
    with transition(database, run_id) as db:
        run = read_run(db, run_id)
        if repairing:
            archive_failure(db, run)
        elif run["phase"] != "approved" or run["review"]["decision"] != "approve":
            raise ValueError("Execution requires an approved design")
        db.execute("""
            CREATE TABLE IF NOT EXISTS worker_results (
                run_id TEXT NOT NULL REFERENCES runs(run_id),
                role TEXT NOT NULL,
                design_token TEXT NOT NULL,
                result TEXT NOT NULL,
                PRIMARY KEY (run_id, role)
            )
        """)
        db.execute("UPDATE runs SET phase = 'executing' WHERE run_id = ?", (run_id,))

        run = read_run(db, run_id)

    # Release the database lock while Codex works. Only the claimant can publish results.
    results, ready = collect(run)
    with transition(database, run_id) as db:
        current = read_run(db, run_id)
        if current["phase"] != "executing" or current["review"] != run["review"]:
            raise RuntimeError("Run changed during execution")
        for role, result in results.items():
            db.execute("INSERT INTO worker_results VALUES (?, ?, ?, ?)",
                       (run_id, role, run["review"]["design_token"], json.dumps(result)))
        phase = "ready_for_integration" if ready else "execution_failed"
        db.execute("UPDATE runs SET phase = ? WHERE run_id = ?", (phase, run_id))
    return ready


def integrate(database, run_id):
    from delivery.execution import assemble

    if not database.is_file():
        raise LookupError(f"Unknown run ID: {run_id}")
    with transition(database, run_id) as db:
        run = read_run(db, run_id)
        if run["phase"] == "candidate_ready":
            return
        if run["phase"] != "ready_for_integration" or run["review"]["decision"] != "approve":
            raise ValueError("Integration requires two successful workers and an approved design")
        proposals = {}
        for worker in db.execute("SELECT * FROM worker_results WHERE run_id = ?", (run_id,)):
            if worker["design_token"] != run["review"]["design_token"]:
                raise ValueError("Worker result belongs to a different design")
            proposals[worker["role"]] = json.loads(worker["result"]).get("files")
        candidate = assemble(run, proposals)
        db.execute("CREATE TABLE IF NOT EXISTS candidates (run_id TEXT PRIMARY KEY, details TEXT NOT NULL)")
        db.execute("INSERT INTO candidates VALUES (?, ?)", (run_id, json.dumps(candidate)))
        db.execute("UPDATE runs SET phase = 'candidate_ready' WHERE run_id = ?", (run_id,))
        git("update-ref", "refs/delivery/candidates/" + run_id, candidate["sha"])


def release_token(run):
    payload = [run["review"]["design_token"], run["candidate"]["sha"], run["verification"]]
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def verify_candidate(database, run_id):
    from delivery.verification import run_checks

    run = status(database, run_id)
    if run["phase"] not in ("candidate_ready", "verification_failed"):
        raise ValueError("Verification requires an integrated candidate")
    sha = run["candidate"]["sha"]
    if git("rev-parse", "refs/delivery/candidates/" + run_id) != sha:
        raise ValueError("Candidate reference changed")
    checks = run_checks(sha)
    passed = checks["build"] == checks["smoke"] == "passed"
    with transition(database, run_id) as db:
        if read_run(db, run_id) != run:
            raise ValueError("Candidate or workflow changed during verification")
        db.execute("""
            CREATE TABLE IF NOT EXISTS verifications (
                run_id TEXT PRIMARY KEY REFERENCES runs(run_id),
                evidence TEXT NOT NULL
            )
        """)
        checks["checked_at"] = datetime.now(timezone.utc).isoformat()
        db.execute("INSERT OR REPLACE INTO verifications VALUES (?, ?)", (run_id, json.dumps(checks)))
        phase = "release_review" if passed else "verification_failed"
        db.execute("UPDATE runs SET phase = ? WHERE run_id = ?", (phase, run_id))
    return passed


def review_release(db, run, token, reviewer, decision):
    if token != run["release_token"]:
        raise ValueError("Release token mismatch. Inspect the verified candidate with status.")
    run_id = run["run_id"]
    sha = run["candidate"]["sha"]
    if git("rev-parse", "refs/delivery/candidates/" + run_id) != sha:
        raise ValueError("Candidate reference changed")
    db.execute("""
        CREATE TABLE IF NOT EXISTS release_reviews (
            run_id TEXT PRIMARY KEY REFERENCES runs(run_id),
            candidate_sha TEXT NOT NULL,
            release_token TEXT NOT NULL,
            reviewer TEXT NOT NULL,
            decision TEXT NOT NULL,
            reviewed_at TEXT NOT NULL
        )
    """)
    db.execute("INSERT INTO release_reviews VALUES (?, ?, ?, ?, ?, ?)",
               (run_id, sha, token, reviewer.strip(), decision, datetime.now(timezone.utc).isoformat()))
    phase = "accepted" if decision == "approve" else "release_rejected"
    db.execute("UPDATE runs SET phase = ? WHERE run_id = ?", (phase, run_id))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("start", help="Record a requirement at HEAD").add_argument("requirement")
    revision = commands.add_parser("revise", help="Replace a pending requirement and invalidate prior approvals")
    revision.add_argument("run_id")
    revision.add_argument("requirement")
    clarification = commands.add_parser("clarify", help="Answer the open design questions")
    clarification.add_argument("run_id")
    clarification.add_argument("answer")
    commands.add_parser("analyze", help="Analyze the saved revision with Codex").add_argument("run_id")
    commands.add_parser("rollback", help="Retire failed or interrupted work").add_argument("run_id")
    commands.add_parser("repair", help="Retry workers with failure feedback").add_argument("run_id")
    commands.add_parser("execute", help="Generate approved source and test proposals").add_argument("run_id")
    commands.add_parser("integrate", help="Combine worker proposals in a local Git candidate").add_argument("run_id")
    commands.add_parser("verify", help="Build and smoke-test the candidate").add_argument("run_id")
    commands.add_parser("metrics", help="Summarize a verified history").add_argument("run_id")
    commands.add_parser("replay", help="Verify and print the transition history").add_argument("run_id")
    commands.add_parser("status", help="Read a saved run").add_argument("run_id")
    for action in ("approve", "reject"):
        review = commands.add_parser(action, help=f"{action.capitalize()} the current design or release")
        review.add_argument("run_id")
        review.add_argument("token")
        review.add_argument("--reviewer", required=True)
    args = parser.parse_args()
    try:
        database = Path(git("rev-parse", "--show-toplevel")) / ".runs" / "workflow.db"
        if args.command == "start":
            requirement = args.requirement.strip()
            if not requirement:
                parser.error("A nonblank requirement is required")
            run_id = start(database, requirement)
        else:
            run_id = args.run_id
            if args.command in ("metrics", "replay"):
                events = replay(database, run_id)
                print(json.dumps(audit.metrics(events) if args.command == "metrics" else events, indent=2))
                return
            if args.command == "revise":
                run_id = revise(database, run_id, args.requirement)
            elif args.command == "clarify":
                clarify(database, run_id, args.answer)
            elif args.command == "analyze":
                analyze_run(database, run_id)
            elif args.command == "rollback":
                rollback(database, run_id)
            elif args.command == "verify":
                if not verify_candidate(database, run_id):
                    parser.error("Candidate verification failed. Inspect status for details.")
            elif args.command == "integrate":
                integrate(database, run_id)
            elif args.command in ("execute", "repair"):
                if not execute_run(database, run_id, repairing=args.command == "repair"):
                    parser.error("Worker failed. Inspect status for the run.")
            elif args.command in ("approve", "reject"):
                review_design(database, run_id, args.token, args.reviewer, args.command)
        print(json.dumps(status(database, run_id), indent=2))
    except subprocess.CalledProcessError:
        parser.error("Git command failed. Check the working directory and saved revision.")
    except (LookupError, OSError, sqlite3.Error, ValueError, RuntimeError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
