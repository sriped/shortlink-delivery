"""Record and inspect engineering requirements for the current Git checkout."""
import argparse
import hashlib
from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import subprocess
import uuid


def git(*arguments):
    return subprocess.check_output(["git", *arguments], text=True).strip()


def start(database, requirement):
    base_commit = git("rev-parse", "--verify", "HEAD^{commit}")
    run_id = uuid.uuid4().hex
    created_at = datetime.now(timezone.utc).isoformat()
    database.parent.mkdir(exist_ok=True)
    with closing(sqlite3.connect(database)) as db, db:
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


def read_run(db, run_id):
    db.row_factory = sqlite3.Row
    record = db.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
    if record is None:
        raise LookupError(f"Unknown run ID: {run_id}")
    saved = dict(record)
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
        if saved["phase"] == "candidate_ready":
            row = db.execute("SELECT details FROM candidates WHERE run_id = ?", (run_id,)).fetchone()
            saved["candidate"] = json.loads(row["details"])
        if saved["phase"] in ("ready_for_integration", "execution_failed", "candidate_ready"):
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
    with closing(sqlite3.connect(database)) as db, db:
        # Serialize competing reviews before checking the current revision.
        db.execute("BEGIN IMMEDIATE")
        run = read_run(db, run_id)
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


def analyze_run(database, run_id):
    from delivery.analysis import analyze

    run = status(database, run_id)
    if run["phase"] != "intake":
        return
    proposal = analyze(run)
    phase = "clarification" if proposal["open_questions"] else "design_review"
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS analyses (run_id TEXT PRIMARY KEY, proposal TEXT NOT NULL)")
        updated = db.execute("UPDATE runs SET phase = ? WHERE run_id = ? AND phase = 'intake'",
                             (phase, run_id))
        if updated.rowcount:
            db.execute("INSERT INTO analyses VALUES (?, ?)", (run_id, json.dumps(proposal)))


def execute_run(database, run_id):
    from delivery.execution import collect

    if not database.is_file():
        raise LookupError(f"Unknown run ID: {run_id}")
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        run = read_run(db, run_id)
        if run["phase"] != "approved" or run["review"]["decision"] != "approve":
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

    # Release the database lock while Codex works. Only the claimant can publish results.
    results, ready = collect(run)
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("BEGIN IMMEDIATE")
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
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("BEGIN IMMEDIATE")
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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("start", help="Record a requirement at HEAD").add_argument("requirement")
    commands.add_parser("analyze", help="Analyze the saved revision with Codex").add_argument("run_id")
    commands.add_parser("execute", help="Generate approved source and test proposals").add_argument("run_id")
    commands.add_parser("integrate", help="Combine worker proposals in a local Git candidate").add_argument("run_id")
    commands.add_parser("status", help="Read a saved run").add_argument("run_id")
    for action in ("approve", "reject"):
        review = commands.add_parser(action, help=f"{action.capitalize()} the proposed design")
        review.add_argument("run_id")
        review.add_argument("design_token")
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
            if args.command == "analyze":
                analyze_run(database, run_id)
            elif args.command == "integrate":
                integrate(database, run_id)
            elif args.command == "execute":
                if not execute_run(database, run_id):
                    parser.error("Worker failed. Inspect status for the run.")
            elif args.command in ("approve", "reject"):
                review_design(database, run_id, args.design_token, args.reviewer, args.command)
        print(json.dumps(status(database, run_id), indent=2))
    except subprocess.CalledProcessError:
        parser.error("Git command failed. Check the working directory and saved revision.")
    except (LookupError, OSError, sqlite3.Error, ValueError, RuntimeError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
