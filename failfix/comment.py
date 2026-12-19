"""Turns FailFix's results into the Markdown text of the PR comment.

This file only builds text; it does not talk to GitHub. That keeps it easy to
test: give it results, check the Markdown it returns.

The comment has:
  - a hidden marker <!-- failfix:run-ID --> so FailFix can find and EDIT its
    own comment later (one comment per run, never duplicates),
  - one section per failed job: what broke, evidence, fix, real or flaky,
  - the flaky rule, word for word, in a collapsible block,
  - a hidden data block with the results for the history sync (history.py).
"""

import re
from dataclasses import dataclass
from datetime import datetime, timezone

from .classifier_regex import Classification
from .config import FLAKY_RULE
from .flaky import JobVerdict, Verdict
from .github_client import comment_marker
from .history import encode_data_block

GITHUB_COMMENT_LIMIT = 65000  # GitHub rejects comments longer than 65,536 characters

# Shown when no re-run information exists (e.g. local --log-file mode, or the re-run could not start).
FLAKY_NOT_CHECKED = "⚪ NOT CHECKED — no re-run of this job was available to compare."

VERDICT_ICONS = {
    Verdict.FLAKY: "🟡",
    Verdict.REAL: "🔴",
    Verdict.PENDING: "⏳",
    Verdict.NOT_CHECKED: "⚪",
}


@dataclass
class JobReport:
    """Everything we know about one failed job."""

    job_name: str
    classification: Classification
    failed_step: str | None = None
    job_url: str | None = None
    flaky_verdict: JobVerdict | str | None = None
    flips: int | None = None          # secondary signal, None = not checked
    flip_window: int = 20


def _code_block(lines: list[str]) -> str:
    """Wrap lines in a code block whose fence is longer than any backtick run inside."""
    text = "\n".join(lines) if lines else "(no evidence lines found)"
    longest = max((len(m) for m in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}text\n{text}\n{fence}"


def classified_by(c: Classification, model: str | None = None) -> str:
    """The line that tells the reader how the result was produced."""
    if c.method == "llm":
        label = f"LLM ({model})" if model else "LLM"
        note = f" · evidence from {c.extra['evidence_source']}" if c.extra.get("evidence_source") else ""
        return f"_Classified by: {label} (fallback: regex){note}_"
    if c.fallback_reason:
        return f"_Classified by regex fallback (LLM not used: {c.fallback_reason})_"
    return "_Classified by: regex_"


def classifier_label(c: Classification) -> str:
    """Short name saved in the history: llm, regex-fallback or regex."""
    if c.method == "llm":
        return "llm"
    return "regex-fallback" if c.fallback_reason else "regex"


def verdict_text(verdict: JobVerdict | str | None) -> str:
    if verdict is None:
        return FLAKY_NOT_CHECKED
    if isinstance(verdict, str):
        return verdict
    return f"{VERDICT_ICONS[verdict.verdict]} {verdict.verdict.value} — {verdict.reason}"


def verdict_name(verdict: JobVerdict | str | None) -> str:
    if isinstance(verdict, JobVerdict):
        return verdict.verdict.value
    return Verdict.NOT_CHECKED.value


def flips_text(report: JobReport) -> str | None:
    if report.flips is None:
        return None
    return (f"_History (extra info, not used for the verdict): this job flipped fail→pass on "
            f"{report.flips} other run(s) in the last {report.flip_window} runs._")


def render_job(report: JobReport, model: str | None = None) -> str:
    c = report.classification
    title = f"`{report.job_name}`"
    if report.job_url:
        title = f"[{title}]({report.job_url})"
    if report.failed_step:
        title += f" — step: _{report.failed_step}_"

    parts = [
        f"#### ❌ Job {title}",
        f"**What broke:** `{c.category}` — {c.explanation}",
        "**Evidence:**",
        _code_block(c.evidence_lines),
        f"**Suggested fix:** {c.suggested_fix}",
        f"**Real or flaky:** {verdict_text(report.flaky_verdict)}",
    ]
    history_line = flips_text(report)
    if history_line:
        parts.append(history_line)
    parts.append(classified_by(c, model))
    return "\n\n".join(parts)


def build_records(repo: str | None, run_id: int, reports: list[JobReport], head_sha: str | None,
                  run_url: str | None, attempt: int | None) -> list[dict]:
    """The machine-readable version of the comment (one dict per failed job)."""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return [{
        "repo": repo, "run_id": run_id, "attempt": attempt, "job_name": r.job_name,
        "category": r.classification.category, "verdict": verdict_name(r.flaky_verdict),
        "classifier": classifier_label(r.classification),
        "fallback_reason": r.classification.fallback_reason, "flips": r.flips,
        "head_sha": head_sha, "run_url": run_url, "job_url": r.job_url, "timestamp": now,
    } for r in reports]


def render_comment(
    run_id: int,
    reports: list[JobReport],
    head_sha: str | None = None,
    run_url: str | None = None,
    attempt: int | None = None,
    model: str | None = None,
    rerun_attempt: int | None = None,
    records: list[dict] | None = None,
) -> str:
    """Build the full comment: marker, header, one section per failed job, the rule, hidden data.

    `attempt` is the attempt that failed; `rerun_attempt` the re-run it was compared with.
    """
    header = "### 🔧 FailFix report"
    run_text = f"run #{run_id}"
    if run_url:
        run_text = f"[{run_text}]({run_url})"
    details = [f"Failed {run_text}"]
    if attempt:
        details.append(f"attempt {attempt}")
    if rerun_attempt:
        details.append(f"re-run: attempt {rerun_attempt}")
    if head_sha:
        details.append(f"commit `{head_sha[:7]}`")
    summary = " · ".join(details)

    if reports:
        body = "\n\n---\n\n".join(render_job(r, model) for r in reports)
    else:
        body = "No failed jobs were found in this run (it may have been cancelled)."

    rule = (f"<details><summary>How FailFix decides “flaky”</summary>\n\n> **{FLAKY_RULE}**\n\n"
            "FailFix re-runs the failed jobs once (same commit) and compares the two attempts. "
            "Failed then passed = 🟡 FLAKY. Failed again = 🔴 REAL FAILURE.\n</details>")

    data = encode_data_block(records) if records else ""
    comment = f"{comment_marker(run_id)}\n{header}\n{summary}\n\n{body}\n\n{rule}\n"
    if len(comment) + len(data) > GITHUB_COMMENT_LIMIT:
        comment = comment[:GITHUB_COMMENT_LIMIT - len(data) - 40] + "\n\n_(comment truncated)_\n"
    return comment + (data + "\n" if data else "")
