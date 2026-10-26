"""Read-only receipt inspection; never loads credentials or starts requests."""

import argparse
import json
import sqlite3
from pathlib import Path

from app.verification.request_journal import JournalBlocked, RequestJournal


def inspect(path):
    journal = RequestJournal.__new__(RequestJournal)
    journal.db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    journal.db.row_factory = sqlite3.Row
    journal.db.execute("BEGIN")
    try:
        reason = None
        try:
            journal.check_inflight()
        except JournalBlocked as exc:
            reason = str(exc)
            if reason != "UNKNOWN_INFLIGHT_REQUEST":
                return {"receipt_integrity": "failed", "reason": reason}
        return {
            "receipt_integrity": "passed",
            "blocked_reason": reason,
            "accounting": journal.accounting(),
            "arms": [
                dict(row)
                for row in journal.db.execute("SELECT * FROM arms ORDER BY started")
            ],
            "case_receipts": [
                dict(row)
                for row in journal.db.execute(
                    "SELECT arm, COUNT(*) AS cases FROM cases GROUP BY arm"
                )
            ],
            "scope": "Internal receipt checks only; resuming also validates input, profile, code and runtime identity.",
        }
    finally:
        journal.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(inspect(args.database), ensure_ascii=False, indent=2))
