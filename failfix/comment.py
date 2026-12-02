"""Turns FailFix's results into the Markdown text of the PR comment.

This file only builds text; it does not talk to GitHub. That keeps it easy to
test: give it results, check the Markdown it returns.
"""

import re
from dataclasses import dataclass

from .classifier_regex import Classification
from .github_client import comment_marker

GITHUB_COMMENT_LIMIT = 65000  # GitHub rejects comments longer than 65,536 characters

# Phase 1 placeholder. Phase 2 replaces it with FLAKY / REAL FAILURE / PENDING.
FLAKY_NOT_CHECKED = "⏳ not checked yet (flaky detection is added in Phase 2)"


@dataclass
class JobReport:
    """Everything we know about one failed job."""

    job_name: str
    classification: Classification
    failed_step: str | None = None
    job_url: str | None = None
    flaky_verdict: str | None = None  # filled in by Phase 2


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
        f"**Real or flaky:** {report.flaky_verdict or FLAKY_NOT_CHECKED}",
        classified_by(c, model),
    ]
    return "\n\n".join(parts)


def render_comment(
    run_id: int,
    reports: list[JobReport],
    head_sha: str | None = None,
    run_url: str | None = None,
    attempt: int | None = None,
    model: str | None = None,
) -> str:
    """Build the full comment: a hidden marker, a header, then one section per failed job."""
    header = "### 🔧 FailFix report"
    run_text = f"run #{run_id}"
    if run_url:
        run_text = f"[{run_text}]({run_url})"
    details = [f"Failed {run_text}"]
    if attempt:
        details.append(f"attempt {attempt}")
    if head_sha:
        details.append(f"commit `{head_sha[:7]}`")
    summary = " · ".join(details)

    if reports:
        body = "\n\n---\n\n".join(render_job(r, model) for r in reports)
    else:
        body = "No failed jobs were found in this run (it may have been cancelled)."

    comment = f"{comment_marker(run_id)}\n{header}\n{summary}\n\n{body}\n"
    if len(comment) > GITHUB_COMMENT_LIMIT:
        comment = comment[:GITHUB_COMMENT_LIMIT] + "\n\n_(comment truncated)_\n"
    return comment
