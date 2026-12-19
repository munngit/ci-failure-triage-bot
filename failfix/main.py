"""FailFix entry point.

Two ways to run it:

1. ACTION MODE (inside GitHub Actions, the normal case):
       python -m failfix.main
   Reads the `workflow_run` event that GitHub wrote to $GITHUB_EVENT_PATH.

   a) The CI run FAILED on attempt 1:
        classify every failed job -> re-run the failed jobs once (attempt 2)
        -> post the comment with verdict PENDING -> wait for attempt 2
        -> compare the attempts -> EDIT the same comment with FLAKY / REAL FAILURE.
   b) The event is for attempt 2 or later (passed OR failed):
        compare it with the attempt before -> edit the same comment.
      (This is a safety net: if (a) stopped waiting, (b) still finishes the job.)

2. LOCAL MODE (on your own computer, for testing and demos):
       python -m failfix.main --log-file tests/fixtures/dependency.txt
       python -m failfix.main --run-id 123456 --repo owner/repo --dry-run
   The first classifies a saved log file and prints the comment.
   The second analyses a real GitHub run (no re-run is started) and prints the
   comment WITHOUT posting it; it also saves the result in the local history.
"""

import argparse
import json
import os
import sys
from pathlib import Path

from .classifier_llm import classify_with_llm
from .classifier_regex import classify_with_regex
from .comment import JobReport, build_records, render_comment
from .config import Config, load_config
from .flaky import JobVerdict, Verdict, compare_attempts, count_flips, failed_step, job_failed, should_rerun
from .github_client import GitHubClient, GitHubError, comment_marker
from .history import decode_data_block, save_records
from .log_extractor import extract_failure_section

# Kept under its Phase 1 name; the logic now lives in flaky.py.
failed_step_name = failed_step


def analyse_log(raw_log: str, config: Config, regex_only: bool = False, llm_client=None):
    """The core pipeline for ONE log: extract the failing section, then classify it."""
    section = extract_failure_section(raw_log, config.context_lines, config.max_log_chars)
    if regex_only:
        return classify_with_regex(section)
    return classify_with_llm(section, config, client=llm_client)


def build_reports(gh: GitHubClient, failed_jobs: list[dict], config: Config, regex_only: bool = False,
                  llm_client=None) -> list[JobReport]:
    """Download and analyse the log of every failed job."""
    reports = []
    for job in failed_jobs:
        try:
            raw_log = gh.get_job_log(job["id"])
        except GitHubError as exc:
            print(f"[failfix] could not download log for job {job.get('name')}: {exc}")
            raw_log = ""
        reports.append(JobReport(
            job_name=job.get("name", f"job {job['id']}"),
            classification=analyse_log(raw_log, config, regex_only, llm_client),
            failed_step=failed_step(job),
            job_url=job.get("html_url"),
            flip_window=config.flip_window,
        ))
    return reports


def add_flip_counts(gh: GitHubClient, run: dict, reports: list[JobReport], config: Config) -> None:
    """Secondary signal: count fail->pass flips of each job on OTHER recent runs.

    Only runs that were re-run (attempt > 1) can contain a flip, so only those
    cost extra API calls. Any API problem just leaves the count empty.
    """
    workflow_id = run.get("workflow_id")
    if not workflow_id or not reports:
        return
    try:
        other_runs = []
        for other in gh.list_recent_runs(workflow_id, config.flip_window):
            if other.get("id") == run.get("id"):
                continue                         # "other" runs only
            attempts = other.get("run_attempt") or 1
            if attempts < 2:
                continue                         # never re-run, so it cannot contain a flip
            other_runs.append([gh.get_attempt_jobs(other["id"], n) for n in range(1, attempts + 1)])
    except GitHubError as exc:
        print(f"[failfix] could not read recent runs for the flip history: {exc}")
        return
    for report in reports:
        report.flips = count_flips(other_runs, report.job_name)


def apply_verdicts(reports: list[JobReport], verdicts: dict[str, JobVerdict]) -> None:
    for report in reports:
        report.flaky_verdict = verdicts.get(report.job_name)


def find_failed_attempt(gh: GitHubClient, run_id: int, attempt: int) -> tuple[int, list[dict]]:
    """Which attempt does the report describe? Normally the one BEFORE the latest
    (the failure that was re-run). If that attempt did not fail, the latest one."""
    if attempt >= 2:
        previous = gh.get_attempt_jobs(run_id, attempt - 1)
        if any(job_failed(j) for j in previous):
            return attempt - 1, previous
    return attempt, gh.get_attempt_jobs(run_id, attempt)


def write_step_summary(markdown: str) -> None:
    """Also show the report on the Actions run page (works even when there is no PR)."""
    path = os.getenv("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(markdown + "\n")


def save_history(config: Config, records: list[dict]) -> None:
    """Save results locally. Never let a history problem stop the bot."""
    try:
        save_records(config.history_db, records)
    except Exception as exc:  # noqa: BLE001 - the comment matters more than the history
        print(f"[failfix] could not save history to {config.history_db}: {exc}")


class Publisher:
    """Renders the comment and creates/edits it. Called once with PENDING and
    again with the final verdict; both times it edits the SAME comment."""

    def __init__(self, gh: GitHubClient, config: Config, run: dict, pr_number: int | None):
        self.gh, self.config, self.run, self.pr_number = gh, config, run, pr_number

    def publish(self, reports: list[JobReport], failed_attempt: int, rerun_attempt: int | None,
                final: bool) -> str:
        run = self.run
        records = build_records(self.config.repository, run["id"], reports, run.get("head_sha"),
                                run.get("html_url"), rerun_attempt or failed_attempt)
        body = render_comment(run["id"], reports, run.get("head_sha"), run.get("html_url"),
                              failed_attempt, self.config.model, rerun_attempt, records)
        if final:
            write_step_summary(body)
            save_history(self.config, records)
        if self.pr_number is None:
            print(body)
            if final:
                print("[failfix] no pull request found for this commit; report written to the job summary only.")
        else:
            comment = self.gh.upsert_comment(self.pr_number, body, comment_marker(run["id"]))
            print(f"[failfix] comment {'updated' if final else 'posted (PENDING)'}: {comment.get('html_url')}")
        return body


def already_final(gh: GitHubClient, pr_number: int | None, run_id: int, attempt: int) -> bool:
    """True if our comment already shows a final verdict for this attempt (no work to do)."""
    if pr_number is None:
        return False
    existing = gh.find_comment(pr_number, comment_marker(run_id))
    records = decode_data_block(existing.get("body", "")) if existing else []
    return bool(records) and all(r.get("attempt") == attempt and r.get("verdict") != Verdict.PENDING.value
                                 for r in records)


def first_failure(gh, config, run, publisher, regex_only, llm_client) -> int:
    """Path (a): attempt 1 failed. Classify, re-run once, wait, compare, edit."""
    run_id, sha = run["id"], run.get("head_sha")
    failed_jobs = [j for j in gh.get_attempt_jobs(run_id, 1) if job_failed(j)]
    reports = build_reports(gh, failed_jobs, config, regex_only, llm_client)
    add_flip_counts(gh, run, reports, config)

    if not (config.auto_rerun and should_rerun(1)):
        publisher.publish(reports, 1, None, final=True)
        return 0
    try:
        gh.rerun_failed_jobs(run_id)
    except GitHubError as exc:
        reason = f"could not start the re-run ({exc}); check that the workflow has `actions: write`."
        apply_verdicts(reports, {r.job_name: JobVerdict(Verdict.NOT_CHECKED, reason, 1) for r in reports})
        publisher.publish(reports, 1, None, final=True)
        return 0

    pending = compare_attempts(failed_jobs, [], 1, 2, sha, sha)   # no attempt-2 jobs yet -> PENDING
    apply_verdicts(reports, pending)
    publisher.publish(reports, 1, 2, final=False)

    if config.rerun_wait_minutes <= 0:
        return 0
    print(f"[failfix] waiting up to {config.rerun_wait_minutes:g} min for the re-run (attempt 2) to finish...")
    finished = gh.wait_for_attempt(run_id, 2, config.rerun_wait_minutes * 60, config.poll_seconds)
    if finished is None:
        print("[failfix] re-run did not finish in time; the comment stays PENDING "
              "(it is updated when FailFix runs for attempt 2).")
        save_history(config, build_records(config.repository, run_id, reports, sha, run.get("html_url"), 2))
        return 0

    verdicts = compare_attempts(failed_jobs, gh.get_attempt_jobs(run_id, 2), 1, 2, sha, finished.get("head_sha"))
    apply_verdicts(reports, verdicts)
    publisher.publish(reports, 1, 2, final=True)
    return 0


def later_attempt(gh, config, run, publisher, regex_only, llm_client) -> int:
    """Path (b): an event for attempt >= 2. Compare with the attempt before; never re-run again."""
    run_id, attempt, sha = run["id"], run["run_attempt"], run.get("head_sha")
    if already_final(gh, publisher.pr_number, run_id, attempt):
        print(f"[failfix] the comment already has the final verdict for attempt {attempt}; nothing to do.")
        return 0

    failed_attempt, attempt_jobs = find_failed_attempt(gh, run_id, attempt)
    failed_jobs = [j for j in attempt_jobs if job_failed(j)]
    if not failed_jobs:
        print(f"[failfix] attempt {attempt} has no failed jobs to report; nothing to do.")
        return 0
    reports = build_reports(gh, failed_jobs, config, regex_only, llm_client)
    add_flip_counts(gh, run, reports, config)

    if failed_attempt < attempt:
        verdicts = compare_attempts(failed_jobs, gh.get_attempt_jobs(run_id, attempt),
                                    failed_attempt, attempt, sha, sha)
        apply_verdicts(reports, verdicts)
        publisher.publish(reports, failed_attempt, attempt, final=True)
    else:
        reason = (f"attempt {attempt} is already a re-run, and FailFix only re-runs automatically once; "
                  "there is no passing attempt before it to compare with.")
        apply_verdicts(reports, {r.job_name: JobVerdict(Verdict.NOT_CHECKED, reason, attempt) for r in reports})
        publisher.publish(reports, attempt, None, final=True)
    return 0


def run_action(config: Config, regex_only: bool = False, llm_client=None) -> int:
    """ACTION MODE: triggered by a `workflow_run` event."""
    if not config.event_path or not Path(config.event_path).exists():
        print("[failfix] GITHUB_EVENT_PATH is missing; are we running inside GitHub Actions?")
        return 1
    event = json.loads(Path(config.event_path).read_text(encoding="utf-8"))

    run = event.get("workflow_run")
    if not run:
        print("[failfix] this event is not a workflow_run event; nothing to do.")
        return 0
    attempt = run.get("run_attempt") or 1
    run["run_attempt"] = attempt
    conclusion = run.get("conclusion")

    first = conclusion == "failure" and attempt == 1
    follow_up = attempt >= 2 and conclusion in ("success", "failure")
    if not (first or follow_up):
        print(f"[failfix] run attempt {attempt} concluded '{conclusion}'; nothing to do.")
        return 0

    print(f"[failfix] run {run['id']} attempt {attempt} ({conclusion}) on commit {run.get('head_sha')}")
    try:
        gh = GitHubClient(config.github_token, config.repository, config.api_url)
        # The event lists PRs for branches in the same repo; otherwise ask the API.
        pulls = run.get("pull_requests") or []
        sha = run.get("head_sha")
        pr_number = pulls[0]["number"] if pulls else (gh.find_pr_for_commit(sha) if sha else None)
        publisher = Publisher(gh, config, run, pr_number)
        if first:
            return first_failure(gh, config, run, publisher, regex_only, llm_client)
        return later_attempt(gh, config, run, publisher, regex_only, llm_client)
    except GitHubError as exc:
        print(f"[failfix] GitHub API error: {exc}")
        return 1


def run_local(config: Config, run_id: int, dry_run: bool, regex_only: bool) -> int:
    """LOCAL MODE for a real run: analyse it as it is now (never starts a re-run)."""
    try:
        gh = GitHubClient(config.github_token, config.repository, config.api_url)
        run = gh.get_run(run_id)
        attempt = run.get("run_attempt") or 1
        failed_attempt, attempt_jobs = find_failed_attempt(gh, run_id, attempt)
        failed_jobs = [j for j in attempt_jobs if job_failed(j)]
        reports = build_reports(gh, failed_jobs, config, regex_only)
        add_flip_counts(gh, run, reports, config)
        rerun_attempt = None
        if failed_attempt < attempt:
            rerun_attempt = attempt
            apply_verdicts(reports, compare_attempts(failed_jobs, gh.get_attempt_jobs(run_id, attempt),
                                                     failed_attempt, attempt, run.get("head_sha"),
                                                     run.get("head_sha")))
        pr_number = None if dry_run else gh.find_pr_for_commit(run.get("head_sha"))
    except GitHubError as exc:
        print(f"[failfix] GitHub API error: {exc}")
        return 1

    records = build_records(config.repository, run_id, reports, run.get("head_sha"), run.get("html_url"),
                            rerun_attempt or failed_attempt)
    body = render_comment(run_id, reports, run.get("head_sha"), run.get("html_url"), failed_attempt,
                          config.model, rerun_attempt, records)
    save_history(config, records)
    if dry_run or pr_number is None:
        print(body)
        if not dry_run:
            print("[failfix] no PR found for this commit; printed instead of posting.")
        return 0
    comment = gh.upsert_comment(pr_number, body, comment_marker(run_id))
    print(f"[failfix] comment posted: {comment.get('html_url')}")
    return 0


def main(argv: list[str] | None = None) -> int:
    # Windows terminals may not print emoji without this.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    parser = argparse.ArgumentParser(description="FailFix - CI failure triage bot")
    parser.add_argument("--log-file", help="LOCAL: classify a saved log file and print the comment")
    parser.add_argument("--run-id", type=int, help="LOCAL: analyse a real GitHub run (needs GITHUB_TOKEN)")
    parser.add_argument("--repo", help="LOCAL: owner/repo for --run-id (default: $GITHUB_REPOSITORY)")
    parser.add_argument("--dry-run", action="store_true", help="print the comment instead of posting it")
    parser.add_argument("--regex-only", action="store_true", help="skip the LLM and use regex rules only")
    parser.add_argument("--json", action="store_true", help="with --log-file: print the raw result as JSON")
    args = parser.parse_args(argv)

    config = load_config()
    if args.repo:
        config.repository = args.repo
    regex_only = args.regex_only or os.getenv("INPUT_REGEX_ONLY", "").lower() == "true"

    if args.log_file:
        raw_log = Path(args.log_file).read_text(encoding="utf-8", errors="replace")
        result = analyse_log(raw_log, config, regex_only)
        if args.json:
            print(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
        else:
            report = JobReport(job_name=Path(args.log_file).name, classification=result)
            print(render_comment(run_id=0, reports=[report], model=config.model))
        return 0

    if args.run_id:
        return run_local(config, args.run_id, args.dry_run, regex_only)

    return run_action(config, regex_only)


if __name__ == "__main__":
    sys.exit(main())
