"""Hash-linked state snapshots for offline inspection."""
from datetime import datetime, timezone
import hashlib
import json


def digest(sequence, previous, stamp, payload):
    data = json.dumps([sequence, previous, stamp, payload], separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()


def append(db, run):
    db.execute("""CREATE TABLE IF NOT EXISTS events (
        run_id TEXT, sequence INTEGER, recorded TEXT, payload TEXT, digest TEXT,
        PRIMARY KEY(run_id, sequence))""")
    last = db.execute("SELECT sequence, digest FROM events WHERE run_id = ? ORDER BY sequence DESC LIMIT 1",
                      (run["run_id"],)).fetchone()
    sequence, previous = (last[0] + 1, last[1]) if last else (1, "")
    stamp = datetime.now(timezone.utc).isoformat()
    payload = json.dumps(run, sort_keys=True)
    db.execute("INSERT INTO events VALUES (?, ?, ?, ?, ?)",
               (run["run_id"], sequence, stamp, payload, digest(sequence, previous, stamp, payload)))


def history(db, run):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='events'").fetchone():
        raise ValueError("No recorded history for this run")
    events = []
    previous = ""
    for row in db.execute("SELECT sequence, recorded, payload, digest FROM events WHERE run_id = ? ORDER BY sequence",
                          (run["run_id"],)):
        sequence, stamp, payload, checksum = row
        if sequence != len(events) + 1 or digest(sequence, previous, stamp, payload) != checksum:
            raise ValueError(f"Invalid event chain at position {len(events) + 1}")
        snapshot = json.loads(payload)
        if snapshot["run_id"] != run["run_id"]:
            raise ValueError("Event belongs to a different run")
        events.append({"sequence": sequence, "at": stamp, "state": snapshot, "digest": checksum})
        previous = checksum
    if not events:
        raise ValueError("No recorded history for this run")
    if events[-1]["state"] != run:
        raise ValueError("Saved state differs from the last event")
    return events
