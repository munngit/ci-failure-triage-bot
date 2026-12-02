"""All settings for FailFix, read from environment variables.

Nothing secret is ever written in the code. Secrets come from:
  - GitHub Secrets (when running as a GitHub Action), or
  - a local .env / shell variable (when running on your own machine).
"""

import os
from dataclasses import dataclass

# The six fixed failure categories. Every log gets exactly one of these.
CATEGORIES = ("dependency", "test", "syntax", "timeout", "configuration", "other")

# The exact flaky rule required by the supervisor (used in Phase 2, the README
# and the PR comment). Kept here so there is only ONE copy of the wording.
FLAKY_RULE = (
    "A test is FLAKY if, on the same commit SHA, the same job failed on one run "
    "attempt and then passed when re-run, with no code change in between."
)

# Default Claude model. Can be changed without touching code via FAILFIX_MODEL.
DEFAULT_MODEL = "claude-opus-5-5"


@dataclass
class Config:
    """A simple container for every setting FailFix needs."""

    github_token: str | None
    anthropic_api_key: str | None
    model: str
    llm_timeout: float          # seconds to wait for the LLM before falling back
    repository: str | None      # "owner/repo", set by GitHub Actions
    event_path: str | None      # path to the JSON file describing the trigger event
    api_url: str                # GitHub API base URL
    context_lines: int          # lines of context kept around each error line
    max_log_chars: int          # cap on the extracted section sent to the LLM


def load_config() -> Config:
    """Build a Config from the current environment variables."""
    return Config(
        # Inside a Docker action, inputs arrive as INPUT_<NAME>; we accept both.
        github_token=os.getenv("GITHUB_TOKEN") or os.getenv("INPUT_GITHUB_TOKEN") or None,
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY") or os.getenv("INPUT_ANTHROPIC_API_KEY") or None,
        model=os.getenv("FAILFIX_MODEL") or os.getenv("INPUT_MODEL") or DEFAULT_MODEL,
        llm_timeout=float(os.getenv("FAILFIX_LLM_TIMEOUT", "60")),
        repository=os.getenv("GITHUB_REPOSITORY"),
        event_path=os.getenv("GITHUB_EVENT_PATH"),
        api_url=os.getenv("GITHUB_API_URL", "https://api.github.com"),
        context_lines=int(os.getenv("FAILFIX_CONTEXT_LINES", "30")),
        max_log_chars=int(os.getenv("FAILFIX_MAX_LOG_CHARS", "12000")),
    )
