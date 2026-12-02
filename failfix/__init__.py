"""FailFix - CI Failure Triage Bot.

On every failed GitHub Actions run, FailFix posts one PR comment that answers:
  1. What broke?   (category, plain-English cause, evidence lines, suggested fix)
  2. Real or flaky? (added in Phase 2)
"""

__version__ = "0.1.0"
