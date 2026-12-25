"""Real-or-flaky verdicts.

Rule (config.FLAKY_RULE):

    A test is FLAKY if, on the same commit SHA, the same job failed on one run
    attempt and then passed when re-run, with no code change in between.

After attempt 1 fails, the failed jobs are re-run once as attempt 2 of the same
run. Each failed job is then matched by name in attempt 2:

    failed -> passed   FLAKY
    failed -> failed   REAL FAILURE
    not finished       PENDING

The fail -> pass count on other recent runs is shown as extra information only.
"""

from dataclasses import dataclass
from enum import Enum

from .config import FLAKY_RULE

FAILED = ("failure", "timed_out")
PASSED = ("success",)

# Only attempt 1 is re-run automatically; later attempts never are.
MAX_AUTO_ATTEMPT = 2

__all__ = ["FLAKY_RULE", "Verdict", "JobVerdict", "compare_attempts", "count_flips",
           "should_rerun", "job_failed", "failed_step"]


class Verdict(str, Enum):
    FLAKY = "FLAKY"
    REAL = "REAL FAILURE"
    PENDING = "PENDING"
    NOT_CHECKED = "NOT CHECKED"


@dataclass
class JobVerdict:
    verdict: Verdict
    reason: str
    failed_attempt: int | None = None
    rerun_attempt: int | None = None


def job_failed(job: dict) -> bool:
    return job.get("conclusion") in FAILED


def failed_step(job: dict) -> str | None:
    """Name of the first failed step of a job (e.g. 'Run pytest')."""
    for step in job.get("steps") or []:
        if step.get("conclusion") in FAILED:
            return step.get("name")
    return None


def should_rerun(attempt: int) -> bool:
    return attempt < MAX_AUTO_ATTEMPT


def _short(sha: str | None) -> str:
    return (sha or "?")[:7]


def compare_attempts(failed_jobs: list[dict], rerun_jobs: list[dict], failed_attempt: int,
                     rerun_attempt: int, sha_failed: str | None, sha_rerun: str | None) -> dict[str, JobVerdict]:
    """Apply the flaky rule to every job that failed on `failed_attempt`.

    Returns {job_name: JobVerdict}.
    """
    by_name = {job.get("name"): job for job in rerun_jobs}
    verdicts: dict[str, JobVerdict] = {}

    for job in failed_jobs:
        if not job_failed(job):
            continue
        name = job.get("name")
        a, b = failed_attempt, rerun_attempt

        # Attempts of one run share a SHA; verify rather than assume.
        if sha_failed and sha_rerun and sha_failed != sha_rerun:
            verdicts[name] = JobVerdict(
                Verdict.NOT_CHECKED,
                f"attempts {a} and {b} ran on different commits, so the flaky rule cannot be applied.", a, b)
            continue

        again = by_name.get(name)
        if again is None or again.get("status") != "completed":
            verdicts[name] = JobVerdict(
                Verdict.PENDING,
                f"re-run (attempt {b}) of commit {_short(sha_failed)} has not finished yet; "
                "this comment will be updated.", a, b)
        elif again.get("conclusion") in PASSED:
            verdicts[name] = JobVerdict(
                Verdict.FLAKY,
                f"same commit ({_short(sha_failed)}) failed on attempt {a} and passed on re-run (attempt {b}).",
                a, b)
        elif job_failed(again):
            step_before, step_after = failed_step(job), failed_step(again)
            if step_before and step_after and step_before != step_after:
                detail = f"this time in a different step (`{step_after}` instead of `{step_before}`)"
            else:
                detail = f"in the same step (`{step_after or step_before or 'unknown'}`)"
            verdicts[name] = JobVerdict(
                Verdict.REAL,
                f"same commit ({_short(sha_failed)}) failed on attempt {a} and failed again on re-run "
                f"(attempt {b}) {detail}.", a, b)
        else:  # cancelled or skipped
            verdicts[name] = JobVerdict(
                Verdict.NOT_CHECKED,
                f"the re-run (attempt {b}) ended as '{again.get('conclusion')}', so it cannot decide.", a, b)
    return verdicts


def count_flips(other_runs: list[list[list[dict]]], job_name: str) -> int:
    """Count other runs in which this job failed on one attempt and passed on the next.

    `other_runs` holds the job lists of each run's attempts, in order.
    """
    flips = 0
    for attempts in other_runs:
        for before, after in zip(attempts, attempts[1:]):
            job_before = next((j for j in before if j.get("name") == job_name), None)
            job_after = next((j for j in after if j.get("name") == job_name), None)
            if job_before and job_after and job_failed(job_before) and job_after.get("conclusion") in PASSED:
                flips += 1
                break
    return flips
