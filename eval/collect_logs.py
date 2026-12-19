"""Download failed GitHub Actions job logs from public repositories for labelling.

Usage (needs a GitHub token in GITHUB_TOKEN, set in .env or the environment):

    python eval/collect_logs.py --repos-file eval/repos.txt --per-repo 5 --max-total 50
    python eval/collect_logs.py --repos psf/requests pallets/flask

What it does:
  1. For each repo, lists recent workflow runs whose conclusion is "failure".
  2. For each failed job in those runs, downloads the job log to
     eval/logs/<log_id>.txt   (".txt", because the .gitignore ignores "*.log").
  3. Adds one row per log to eval/labels.csv with `true_category` LEFT EMPTY.
     The labels are filled in BY HAND by the labeller. This script never guesses them.

Running it again skips logs that were already downloaded, so it is safe to repeat.
"""

import argparse
import csv
import os
import sys
from pathlib import Path

# Allow "python eval/collect_logs.py" from the project root to import the failfix package.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from failfix.config import load_env_file  # noqa: E402
from failfix.github_client import GitHubClient, GitHubError  # noqa: E402

EVAL_DIR = Path(__file__).resolve().parent
LABEL_COLUMNS = ["log_id", "repo", "run_url", "true_category", "labeller", "notes"]


def read_repos_file(path: Path) -> list[str]:
    """One 'owner/repo' per line; blank lines and '#' comments are ignored."""
    repos = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            repos.append(line)
    return repos


def existing_log_ids(labels_path: Path) -> set[str]:
    if not labels_path.exists():
        return set()
    with labels_path.open(newline="", encoding="utf-8") as f:
        return {row["log_id"] for row in csv.DictReader(f)}


def append_label_rows(labels_path: Path, rows: list[dict]) -> None:
    """Add rows to labels.csv, writing the header first if the file is new or empty."""
    new_file = not labels_path.exists() or labels_path.stat().st_size == 0
    with labels_path.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=LABEL_COLUMNS)
        if new_file:
            writer.writeheader()
        writer.writerows(rows)


def collect_from_repo(repo: str, token: str, per_repo: int, out_dir: Path, known: set[str]) -> list[dict]:
    """Download up to `per_repo` failed job logs from one repository."""
    gh = GitHubClient(token, repo)
    rows: list[dict] = []
    # Look at a few more runs than needed, because some have no downloadable logs.
    for run in gh.list_failed_runs(limit=per_repo * 3):
        if len(rows) >= per_repo:
            break
        try:
            jobs = gh.get_failed_jobs(run["id"])
        except GitHubError as exc:
            print(f"  skip run {run['id']}: {exc}")
            continue
        for job in jobs:
            if len(rows) >= per_repo:
                break
            log_id = f"{repo.replace('/', '__')}__{job['id']}"
            if log_id in known:
                continue
            try:
                log_text = gh.get_job_log(job["id"])
            except GitHubError as exc:  # logs expire after ~90 days
                print(f"  skip job {job['id']}: {exc}")
                continue
            (out_dir / f"{log_id}.txt").write_text(log_text, encoding="utf-8")
            known.add(log_id)
            rows.append({"log_id": log_id, "repo": repo, "run_url": job.get("html_url") or run.get("html_url"),
                         "true_category": "", "labeller": "", "notes": ""})
            print(f"  saved {log_id}  ({job.get('name')})")
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Collect failed GitHub Actions logs for labelling")
    parser.add_argument("--repos", nargs="*", default=[], help="owner/repo names")
    parser.add_argument("--repos-file", type=Path, help="file with one owner/repo per line")
    parser.add_argument("--per-repo", type=int, default=5, help="max logs per repo (default 5)")
    parser.add_argument("--max-total", type=int, default=50, help="stop after this many new logs (default 50)")
    parser.add_argument("--out", type=Path, default=EVAL_DIR / "logs")
    parser.add_argument("--labels", type=Path, default=EVAL_DIR / "labels.csv")
    args = parser.parse_args(argv)

    load_env_file()
    token = os.getenv("GITHUB_TOKEN")
    if not token:
        print("Please set GITHUB_TOKEN (a personal access token; public-repo read access is enough).")
        return 1

    repos = list(args.repos)
    if args.repos_file:
        repos += read_repos_file(args.repos_file)
    if not repos:
        print("No repositories given. Use --repos or --repos-file.")
        return 1

    args.out.mkdir(parents=True, exist_ok=True)
    known = existing_log_ids(args.labels)
    total = 0
    for repo in repos:
        if total >= args.max_total:
            break
        print(f"{repo}:")
        try:
            rows = collect_from_repo(repo, token, min(args.per_repo, args.max_total - total), args.out, known)
        except GitHubError as exc:
            print(f"  skip repo: {exc}")
            continue
        append_label_rows(args.labels, rows)
        total += len(rows)

    print(f"\nDone: {total} new logs saved to {args.out}. Now fill in `true_category` in {args.labels}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
