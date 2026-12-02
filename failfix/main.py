"""FailFix entry point.

Two ways to run it:

1. ACTION MODE (inside GitHub Actions, the normal case):
       python -m failfix.main
   Reads the `workflow_run` event that GitHub wrote to $GITHUB_EVENT_PATH,
   analyses every failed job of that run and posts/edits ONE PR comment.

2. LOCAL MODE (on your own computer, for testing and demos):
       python -m failfix.main --log-file tests/fixtures/dependency.txt
       python -m failfix.main --run-id 123456 --repo owner/repo --dry-run
   The first classifies a saved log file and prints the comment.
   The second fetches a real run from GitHub and prints the comment
   WITHOUT posting it.
"""

import argparse
import json
import os
import sys
from pathlib import Path

from .classifier_llm import classify_with_llm
from .classifier_regex import classify_with_regex
from .comment import JobReport, render_comment
from .config import Config, load_config
from .github_client import GitHubClient, GitHubError, comment_marker
from .log_extractor import extract_failure_section


def analyse_log(raw_log: str, config: Config, regex_only: bool = False, llm_client=None):
    """The core pipeline for ONE log: extract the failing section, then classify it."""
    section = extract_failure_section(raw_log, config.context_lines, config.max_log_chars)
    if regex_only:
        return classify_with_regex(section)
    return classify_with_llm(section, config, client=llm_client)


def failed_step_name(job: dict) -> str | None:
    """Name of the first step in the job that failed (e.g. 'Run pytest')."""
    for step in job.get("steps") or []:
        if step.get("conclusion") in ("failure", "timed_out"):
            return step.get("name")
    return None


def build_reports(gh: GitHubClient, run_id: int, config: Config, regex_only: bool = False,
                  llm_client=None) -> list[JobReport]:
    """Fetch every failed job of the run and analyse its log."""
    reports = []
    for job in gh.get_failed_jobs(run_id):
        try:
            raw_log = gh.get_job_log(job["id"])
        except GitHubError as exc:
            print(f"[failfix] could not download log for job {job.get('name')}: {exc}")
            raw_log = ""
        classification = analyse_log(raw_log, config, regex_only, llm_client)
        reports.append(JobReport(
            job_name=job.get("name", f"job {job['id']}"),
            classification=classification,
            failed_step=failed_step_name(job),
            job_url=job.get("html_url"),
        ))
    return reports


def write_step_summary(markdown: str) -> None:
    """Also show the report on the Actions run page (works even when there is no PR)."""
    path = os.getenv("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(markdown + "\n")


def run_action(config: Config, regex_only: bool = False) -> int:
    """ACTION MODE: triggered by a `workflow_run` event."""
    if not config.event_path or not Path(config.event_path).exists():
        print("[failfix] GITHUB_EVENT_PATH is missing; are we running inside GitHub Actions?")
        return 1
    event = json.loads(Path(config.event_path).read_text(encoding="utf-8"))

    workflow_run = event.get("workflow_run")
    if not workflow_run:
        print("[failfix] this event is not a workflow_run event; nothing to do.")
        return 0
    if workflow_run.get("conclusion") != "failure":
        print(f"[failfix] run concluded '{workflow_run.get('conclusion')}', not 'failure'; nothing to do.")
        return 0

    run_id = workflow_run["id"]
    head_sha = workflow_run.get("head_sha")
    print(f"[failfix] analysing failed run {run_id} on commit {head_sha}")

    try:
        gh = GitHubClient(config.github_token, config.repository, config.api_url)
        reports = build_reports(gh, run_id, config, regex_only)

        body = render_comment(
            run_id=run_id,
            reports=reports,
            head_sha=head_sha,
            run_url=workflow_run.get("html_url"),
            attempt=workflow_run.get("run_attempt"),
            model=config.model,
        )
        write_step_summary(body)

        # The event lists PRs for branches in the same repo; otherwise ask the API.
        pulls = workflow_run.get("pull_requests") or []
        pr_number = pulls[0]["number"] if pulls else (gh.find_pr_for_commit(head_sha) if head_sha else None)
        if pr_number is None:
            print("[failfix] no pull request found for this commit; report written to the job summary only.")
            print(body)
            return 0

        comment = gh.upsert_comment(pr_number, body, comment_marker(run_id))
        print(f"[failfix] comment posted: {comment.get('html_url')}")
        return 0
    except GitHubError as exc:
        print(f"[failfix] GitHub API error: {exc}")
        return 1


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

    if args.log_file:
        raw_log = Path(args.log_file).read_text(encoding="utf-8", errors="replace")
        result = analyse_log(raw_log, config, args.regex_only)
        if args.json:
            print(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
        else:
            report = JobReport(job_name=Path(args.log_file).name, classification=result)
            print(render_comment(run_id=0, reports=[report], model=config.model))
        return 0

    if args.run_id:
        try:
            gh = GitHubClient(config.github_token, config.repository, config.api_url)
            run = gh.get_run(args.run_id)
            reports = build_reports(gh, args.run_id, config, args.regex_only)
        except GitHubError as exc:
            print(f"[failfix] GitHub API error: {exc}")
            return 1
        body = render_comment(args.run_id, reports, run.get("head_sha"), run.get("html_url"),
                              run.get("run_attempt"), config.model)
        if args.dry_run:
            print(body)
            return 0
        pr_number = gh.find_pr_for_commit(run.get("head_sha"))
        if pr_number is None:
            print(body)
            print("[failfix] no PR found for this commit; printed instead of posting.")
            return 0
        comment = gh.upsert_comment(pr_number, body, comment_marker(args.run_id))
        print(f"[failfix] comment posted: {comment.get('html_url')}")
        return 0

    return run_action(config, args.regex_only)


if __name__ == "__main__":
    sys.exit(main())
