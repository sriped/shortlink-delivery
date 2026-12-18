"""Record and inspect engineering requirements for the current Git checkout."""
import argparse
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


def status(database, run_id):
    if database.is_file():
        with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            record = db.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if record is not None:
                return dict(record)
    raise LookupError(f"Unknown run ID: {run_id}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("start", help="Record a requirement at HEAD").add_argument("requirement")
    commands.add_parser("status", help="Read a saved run").add_argument("run_id")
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
        print(json.dumps(status(database, run_id), indent=2))
    except subprocess.CalledProcessError:
        parser.error("Run inside a Git checkout with at least one commit")
    except (LookupError, OSError, sqlite3.Error) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
