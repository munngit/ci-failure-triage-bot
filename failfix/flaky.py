"""Real or flaky? The supervisor's flaky rule and the verdict logic.

THE RULE (used word for word here, in the PR comment and in the README):

    A test is FLAKY if, on the same commit SHA, the same job failed on one run
    attempt and then passed when re-run, with no code change in between.

How FailFix applies it:
  - When a run fails on attempt 1, FailFix asks GitHub to re-run ONLY the
    failed jobs once (that becomes attempt 2 of the SAME run, so the commit SHA
    is guaranteed to be the same: there is no code change in between).
  - Then it compares each failed job of attempt N with the same job (matched by
    name) in attempt N+1:
        failed -> passed  =>  FLAKY         (exactly the rule above)
        failed -> failed  =>  REAL FAILURE  (it broke again on the same code)
        not finished yet  =>  PENDING       (the comment is edited later)

Secondary signal (extra information only, NEVER used for the verdict):
how many times this same job flipped fail -> pass on OTHER commits in the
last 20 runs of the workflow.

Everything in this file is a pure function (no API calls), so it is easy to
test and to explain.
"""

from dataclasses import dataclass
from enum import Enum

from .config import FLAKY_RULE

# Job conclusions GitHub uses. "timed_out" also counts as a failure.
FAILED = ("failure", "timed_out")
PASSED = ("success",)

# FailFix re-runs once: attempt 1 fails -> it starts attempt 2. It never starts
# attempt 3 by itself (that would hide real failures behind endless retries).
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
    """The real-or-flaky answer for one job."""

    verdict: Verdict
    reason: str                       # one plain-English sentence for the comment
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
    """Only the first attempt is re-run automatically (once)."""
    return attempt < MAX_AUTO_ATTEMPT


def _short(sha: str | None) -> str:
    return (sha or "?")[:7]


def compare_attempts(failed_jobs: list[dict], rerun_jobs: list[dict], failed_attempt: int,
                     rerun_attempt: int, sha_failed: str | None, sha_rerun: str | None) -> dict[str, JobVerdict]:
    """Apply the flaky rule to every job that failed on `failed_attempt`.

    `failed_jobs` / `rerun_jobs` are the job lists of the two attempts (as GitHub
    returns them). Returns {job_name: JobVerdict}.
    """
    by_name = {job.get("name"): job for job in rerun_jobs}
    verdicts: dict[str, JobVerdict] = {}

    for job in failed_jobs:
        if not job_failed(job):
            continue
        name = job.get("name")
        a, b = failed_attempt, rerun_attempt

        # The rule needs the SAME commit. Attempts of one run always share it,
        # but we check anyway rather than assume.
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
        else:  # cancelled / skipped: the re-run tells us nothing
            verdicts[name] = JobVerdict(
                Verdict.NOT_CHECKED,
                f"the re-run (attempt {b}) ended as '{again.get('conclusion')}', so it cannot decide.", a, b)
    return verdicts


def count_flips(other_runs: list[list[list[dict]]], job_name: str) -> int:
    """Secondary signal: on how many OTHER runs did this job flip fail -> pass?

    `other_runs` holds, for each recent run, the job lists of its attempts in
    order: [[attempt1_jobs, attempt2_jobs, ...], ...]. A run counts once if the
    job failed on some attempt and passed on the next one.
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
