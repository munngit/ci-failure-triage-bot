"""Result history.

Each PR comment ends with a hidden data block, <!-- failfix:data BASE64 -->,
holding the results as base64-encoded JSON. `python -m failfix.history sync`
copies these into a local SQLite database, which the dashboard reads. Rows are
keyed by (repo, run_id, job_name), so repeated syncs replace rather than duplicate.
"""

import argparse
import base64
import json
import re
import sqlite3
import sys
from pathlib import Path

COLUMNS = ["repo", "run_id", "attempt", "job_name", "category", "verdict", "classifier",
           "fallback_reason", "flips", "head_sha", "run_url", "job_url", "timestamp"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS results (
    repo            TEXT NOT NULL,
    run_id          INTEGER NOT NULL,
    attempt         INTEGER,          -- the latest attempt FailFix looked at
    job_name        TEXT NOT NULL,
    category        TEXT,             -- dependency / test / syntax / timeout / configuration / other
    verdict         TEXT,             -- FLAKY / REAL FAILURE / PENDING / NOT CHECKED
    classifier      TEXT,             -- llm / regex / regex-fallback
    fallback_reason TEXT,
    flips           INTEGER,          -- secondary signal (fail->pass on other commits)
    head_sha        TEXT,
    run_url         TEXT,
    job_url         TEXT,
    timestamp       TEXT,             -- UTC, ISO 8601
    PRIMARY KEY (repo, run_id, job_name)
)
"""

DATA_RE = re.compile(r"<!-- failfix:data ([A-Za-z0-9+/=]+) -->")


# ---- data block ---------------------------------------------------------------
def encode_data_block(records: list[dict]) -> str:
    payload = base64.b64encode(json.dumps(records, ensure_ascii=False).encode("utf-8")).decode("ascii")
    return f"<!-- failfix:data {payload} -->"


def decode_data_block(comment_body: str) -> list[dict]:
    """Records in a comment's data block; [] if missing or invalid."""
    match = DATA_RE.search(comment_body or "")
    if not match:
        return []
    try:
        data = json.loads(base64.b64decode(match.group(1)).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return []
    return [r for r in data if isinstance(r, dict)] if isinstance(data, list) else []


# ---- SQLite -------------------------------------------------------------------
def connect(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute(SCHEMA)
    return conn


def save_records(db_path: str | Path, records: list[dict]) -> int:
    """Insert or replace rows; return the number written."""
    if not records:
        return 0
    rows = [tuple(r.get(col) for col in COLUMNS) for r in records]
    placeholders = ", ".join("?" for _ in COLUMNS)
    with connect(db_path) as conn:
        conn.executemany(f"INSERT OR REPLACE INTO results ({', '.join(COLUMNS)}) VALUES ({placeholders})", rows)
    conn.close()
    return len(rows)


def load_records(db_path: str | Path) -> list[dict]:
    """All rows, newest first; [] if the database does not exist."""
    if not Path(db_path).exists():
        return []
    conn = connect(db_path)
    try:
        cursor = conn.execute(f"SELECT {', '.join(COLUMNS)} FROM results ORDER BY timestamp DESC")
        return [dict(zip(COLUMNS, row)) for row in cursor.fetchall()]
    finally:
        conn.close()


# ---- sync from GitHub ---------------------------------------------------------
def sync_repo(gh, db_path: str | Path) -> int:
    """Copy the data blocks of all comments in a repository into SQLite."""
    records = []
    for comment in gh.list_issue_comments():
        records.extend(decode_data_block(comment.get("body") or ""))
    return save_records(db_path, records)


def main(argv: list[str] | None = None) -> int:
    from .config import load_config
    from .github_client import GitHubClient, GitHubError

    parser = argparse.ArgumentParser(description="FailFix result history")
    sub = parser.add_subparsers(dest="command", required=True)
    sync = sub.add_parser("sync", help="copy FailFix results from PR comments into the local database")
    sync.add_argument("--repo", action="append", required=True, help="owner/repo (can be repeated)")
    show = sub.add_parser("show", help="print the saved results")
    for p in (sync, show):
        p.add_argument("--db", help="SQLite file (default: $FAILFIX_HISTORY_DB or data/failfix_history.db)")
    args = parser.parse_args(argv)

    config = load_config()
    db = args.db or config.history_db

    if args.command == "show":
        rows = load_records(db)
        if not rows:
            print(f"No results saved yet in {db}.")
        for r in rows:
            print(f"{r['timestamp']}  {r['repo']}  run {r['run_id']}  {r['job_name']}: "
                  f"{r['category']} / {r['verdict']} ({r['classifier']})")
        return 0

    total = 0
    for repo in args.repo:
        try:
            gh = GitHubClient(config.github_token, repo, config.api_url)
            count = sync_repo(gh, db)
        except GitHubError as exc:
            print(f"{repo}: GitHub API error: {exc}")
            return 1
        print(f"{repo}: {count} result(s) saved to {db}")
        total += count
    print(f"Done: {total} result(s).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
