"""Find the part of a CI log that explains the failure.

A GitHub Actions job log can be thousands of lines long. Most of it is setup
noise (checkout, pip install progress, etc.). This module:
  1. cleans each line (removes colour codes and timestamps),
  2. finds the lines that look like errors,
  3. keeps those lines plus some context around them,
  4. caps the total size so the LLM prompt stays small and cheap.
"""

import re

# ANSI escape codes are the invisible characters that make terminal text coloured.
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")

# GitHub prefixes every log line with a timestamp like "2026-12-02T10:15:30.1234567Z ".
TIMESTAMP_RE = re.compile(r"^﻿?\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z ?")

# Lines that strongly suggest "this is where it went wrong".
ERROR_PATTERNS = [
    r"##\[error\]",                 # GitHub's own error marker
    r"Traceback \(most recent call last\)",
    r"\b\w*Error\b:",               # SyntaxError:, ModuleNotFoundError:, AssertionError: ...
    r"\bERROR\b",                   # pip "ERROR: ...", pytest "ERROR collecting"
    r"^E\s{2,}",                    # pytest assertion detail lines start with "E   "
    r"^FAILED\b",                   # pytest short summary
    r"=+ .*\bfailed\b.* =+",        # pytest "==== 1 failed, 3 passed ===="
    r"npm ERR!",
    r"\bfatal:",
    r"exceeded the maximum execution time",
    r"(?i:\btimed out\b)",          # (?i:...) = case-insensitive just for this part
    r"Process completed with exit code [1-9]",
]
# Case-sensitive on purpose: "ERROR" in capitals is a real error marker, while the
# word "error" in lower case appears in many harmless lines.
ERROR_RE = re.compile("|".join(ERROR_PATTERNS))

# Lines that match ERROR_RE but are harmless noise, e.g. a test literally named "test_error".
NOISE_RE = re.compile(r"^(PASSED|ok\b)|\bPASSED\b|0 errors?\b", re.IGNORECASE)


def clean_line(line: str) -> str:
    """Remove the timestamp prefix and colour codes from one log line."""
    line = TIMESTAMP_RE.sub("", line)
    line = ANSI_RE.sub("", line)
    return line.rstrip()


def clean_log(raw_log: str) -> list[str]:
    """Split a raw log into clean lines."""
    return [clean_line(line) for line in raw_log.splitlines()]


def find_error_lines(lines: list[str]) -> list[int]:
    """Return the index of every line that looks like an error."""
    return [i for i, line in enumerate(lines) if ERROR_RE.search(line) and not NOISE_RE.search(line)]


def extract_failure_section(raw_log: str, context_lines: int = 30, max_chars: int = 12000) -> str:
    """Return the most useful part of the log for explaining the failure.

    - If error lines are found, keep each one plus `context_lines` lines before it
      and a few lines after it, merging windows that overlap.
    - If nothing looks like an error, fall back to the last lines of the log
      (the end of a log is usually where the failure is).
    - If the result is still too long, keep the END of it, because the final
      error lines matter most.
    """
    lines = clean_log(raw_log)
    if not lines:
        return ""

    hits = find_error_lines(lines)
    if not hits:
        section = lines[-context_lines * 2:]
    else:
        keep: set[int] = set()
        after = max(5, context_lines // 3)
        for i in hits:
            keep.update(range(max(0, i - context_lines), min(len(lines), i + after + 1)))

        # Build the section in order, marking gaps with "..." so the reader knows
        # lines were skipped.
        section = []
        previous = None
        for i in sorted(keep):
            if previous is not None and i != previous + 1:
                section.append("...")
            section.append(lines[i])
            previous = i

    text = "\n".join(section).strip()
    if len(text) > max_chars:
        text = "...(earlier lines trimmed)...\n" + text[-max_chars:]
    return text
