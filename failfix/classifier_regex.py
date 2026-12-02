"""Regex classifier: the baseline AND the fallback.

It looks for well-known error messages and maps them to one of the six
categories. It is used in two ways:
  1. As the BASELINE in the evaluation (FailFix LLM vs. regex accuracy).
  2. As the FALLBACK when the LLM call fails, so a comment is always posted.

How it decides: rules are checked IN ORDER and the first rule that matches any
line wins. The order matters. For example, a Python file with a SyntaxError
also makes pytest report "1 error", so the syntax rule must come before the
test rule, or every syntax error would be called a test failure.
"""

import re
from dataclasses import asdict, dataclass, field


@dataclass
class Classification:
    """The result shape shared by the regex and LLM classifiers."""

    category: str                      # one of config.CATEGORIES
    explanation: str                   # plain-English cause
    evidence_lines: list[str]          # exact lines copied from the log
    suggested_fix: str
    method: str = "regex"              # "llm" or "regex"
    fallback_reason: str | None = None # why the LLM was not used (if it wasn't)
    extra: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Rule:
    category: str
    pattern: re.Pattern
    explanation: str   # "{detail}" is replaced by the matched text
    fix: str


def _rule(category: str, regex: str, explanation: str, fix: str) -> Rule:
    return Rule(category, re.compile(regex), explanation, fix)


# ---------------------------------------------------------------------------
# The rules, in priority order. A named group (?P<detail>...) captures the most
# useful part of the match (e.g. the missing module name) for the explanation.
# ---------------------------------------------------------------------------
RULES: list[Rule] = [
    # 1. TIMEOUT (strong signals): the job or a test ran out of time.
    _rule("timeout",
          r"has exceeded the maximum execution time|(?P<detail>Failed: Timeout >[\d.]+s)|"
          r"(?P<detail2>\bTimeout(?:Error|Exception)\b)|(?i:\btimed out after\b)",
          "The job or a step ran longer than its time limit and was stopped.",
          "Find the slow or hanging step (network call, infinite loop, deadlock). "
          "Add a timeout to that call, or raise `timeout-minutes` if the work is genuinely long."),

    # 2. SYNTAX: the code could not even be parsed.
    _rule("syntax",
          r"(?P<detail>\b(?:SyntaxError|IndentationError|TabError)\b.*)|"
          r"Unexpected token|ParseError|\bE999\b",
          "The code could not be parsed: {detail}.",
          "Open the file and line named in the error and fix the typo "
          "(missing bracket, colon, quote or wrong indentation)."),

    # 3. DEPENDENCY: a package is missing, cannot be installed, or has changed.
    _rule("dependency",
          r"No module named '?(?P<detail>[\w.\-]+)'?|"
          r"No matching distribution found for (?P<detail2>\S+)|"
          r"Could not find a version that satisfies the requirement|ResolutionImpossible|"
          r"conflicting dependencies|cannot import name|npm ERR! code (?:E404|ERESOLVE|ETARGET)|"
          r"Could not resolve (?:all )?dependencies|failed to select a version",
          "A required package is missing or could not be installed: {detail}.",
          "Check the package name and version in your requirements file "
          "(e.g. `requirements.txt`), add the missing package, or pin a version that exists."),

    # 4. CONFIGURATION: the workflow, environment, secrets or permissions are wrong.
    _rule("configuration",
          r"Invalid workflow file|Unable to resolve action|Can't find 'action\.ya?ml'|"
          r"Input required and not supplied: (?P<detail>\S+)|Bad credentials|"
          r"Resource not accessible by integration|(?P<detail2>\S+: command not found)|"
          r"Permission denied|exit code 127|Unrecognized named-value|"
          r"(?i:environment variable .* (?:not set|missing|required))",
          "The CI setup itself is wrong (workflow file, environment, secrets or permissions): {detail}.",
          "Check the workflow YAML, required secrets/environment variables and the "
          "job's `permissions:`; make sure every command and file it uses exists."),

    # 5. TEST: the code ran, but a test's assertion failed.
    _rule("test",
          r"^FAILED (?P<detail>\S+)|AssertionError|^E\s+assert\b|=+ .*\d+ failed|"
          r"^--- FAIL:|Tests:\s+\d+ failed|There (?:are|were) test failures|^FAIL:",
          "A test failed: {detail}. The code ran, but produced a different result than the test expected.",
          "Run the failing test locally (e.g. `pytest -x`), compare the expected and "
          "actual values shown in the evidence, and fix either the code or the test."),

    # 6. TIMEOUT (weak signal): the run was cancelled, which is usually a timeout.
    _rule("timeout",
          r"The operation was canceled",
          "The run was cancelled before it finished, which usually means a time limit was hit.",
          "Check whether a step hangs, and whether `timeout-minutes` is set too low."),
]

OTHER_EXPLANATION = "No known error pattern was found in the log, so the cause is unclear."
OTHER_FIX = "Read the evidence lines and the full job log; the failing step is shown above."


def _detail(matched: list[tuple[str, re.Match]]) -> str:
    """Pick the most specific text to put into the explanation.

    Prefer a captured group (e.g. the package name or test id) from ANY matching
    line; if no line captured one, use the first matching line itself.
    """
    for _, match in matched:
        for value in match.groupdict().values():
            if value:
                return value.strip().rstrip(".")
    return matched[0][0].strip()[:200]


def classify_with_regex(section: str) -> Classification:
    """Classify an extracted log section using the ordered rules above."""
    lines = [line for line in section.splitlines() if line.strip()]

    for rule in RULES:
        matched = [(line, m) for line in lines if (m := rule.pattern.search(line))]
        if matched:
            detail = _detail(matched)
            evidence = []
            for line, _ in matched:
                if line.strip() not in evidence:
                    evidence.append(line.strip())
            return Classification(
                category=rule.category,
                explanation=rule.explanation.format(detail=detail),
                evidence_lines=evidence[:5],
                suggested_fix=rule.fix.format(detail=detail),
                method="regex",
            )

    # Nothing matched: category "other", with the last few lines as evidence.
    return Classification(
        category="other",
        explanation=OTHER_EXPLANATION,
        evidence_lines=[line.strip() for line in lines[-3:]],
        suggested_fix=OTHER_FIX,
        method="regex",
    )
