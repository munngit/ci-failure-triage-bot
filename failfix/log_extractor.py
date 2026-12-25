"""Extract the failing section of a GitHub Actions job log."""

import re

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
TIMESTAMP_RE = re.compile(r"^﻿?\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z ?")

ERROR_PATTERNS = [
    r"##\[error\]",
    r"Traceback \(most recent call last\)",
    r"\b\w*Error\b:",
    r"\bERROR\b",
    r"^E\s{2,}",                    # pytest assertion detail
    r"^FAILED\b",
    r"=+ .*\bfailed\b.* =+",        # pytest summary line
    r"npm ERR!",
    r"\bfatal:",
    r"exceeded the maximum execution time",
    r"(?i:\btimed out\b)",
    r"Process completed with exit code [1-9]",
]
# Case-sensitive: lower-case "error" appears in many harmless lines.
ERROR_RE = re.compile("|".join(ERROR_PATTERNS))
NOISE_RE = re.compile(r"^(PASSED|ok\b)|\bPASSED\b|0 errors?\b", re.IGNORECASE)


def clean_line(line: str) -> str:
    """Strip the timestamp prefix and ANSI colour codes."""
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
    """Return the error lines with surrounding context, capped at `max_chars`.

    Each error line keeps `context_lines` lines before it and a few after it;
    overlapping windows are merged. Without error lines, the end of the log is
    used. When the section is too long, its end is kept.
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
