"""All settings for FailFix, read from environment variables.

Nothing secret is ever written in the code. Secrets come from:
  - GitHub Secrets (when running as a GitHub Action), or
  - a local .env / shell variable (when running on your own machine).
"""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

# The .env file in the project root (git-ignored). It does not exist inside the Docker image.
ENV_FILE = Path(__file__).resolve().parent.parent / ".env"

# The six fixed failure categories. Every log gets exactly one of these.
CATEGORIES = ("dependency", "test", "syntax", "timeout", "configuration", "other")

# The exact flaky rule required by the supervisor (used in Phase 2, the README
# and the PR comment). Kept here so there is only ONE copy of the wording.
FLAKY_RULE = (
    "A test is FLAKY if, on the same commit SHA, the same job failed on one run "
    "attempt and then passed when re-run, with no code change in between."
)

# Which LLM service to use. Can be changed via FAILFIX_PROVIDER.
DEFAULT_PROVIDER = "groq"

# Default model for each provider. Can be changed without touching code via FAILFIX_MODEL.
DEFAULT_MODELS = {
    "groq": "openai/gpt-oss-120b",     # on the free plan, and supports strict JSON schemas
    "anthropic": "claude-opus-5-5",
}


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
    # ---- Phase 2: flaky detection and history (defaults keep old code working)
    auto_rerun: bool = True             # re-run failed jobs once on attempt 1
    rerun_wait_minutes: float = 20      # how long to wait for the re-run (0 = don't wait)
    poll_seconds: float = 20            # how often to check whether the re-run finished
    flip_window: int = 20               # recent runs checked for the secondary flip signal
    history_db: str = "data/failfix_history.db"   # local SQLite history (git-ignored)
    # ---- LLM provider
    provider: str = DEFAULT_PROVIDER    # "groq" or "anthropic"
    groq_api_key: str | None = None


def load_env_file() -> None:
    """Load the local .env file, if there is one. Variables that are already set win."""
    load_dotenv(ENV_FILE, override=False)


def load_config() -> Config:
    """Build a Config from .env and the environment. Blank values mean "use the default"."""
    load_env_file()
    provider = (os.getenv("FAILFIX_PROVIDER") or os.getenv("INPUT_PROVIDER") or DEFAULT_PROVIDER).strip().lower()
    return Config(
        # Inside a Docker action, inputs arrive as INPUT_<NAME>; we accept both.
        github_token=os.getenv("GITHUB_TOKEN") or os.getenv("INPUT_GITHUB_TOKEN") or None,
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY") or os.getenv("INPUT_ANTHROPIC_API_KEY") or None,
        model=os.getenv("FAILFIX_MODEL") or os.getenv("INPUT_MODEL") or DEFAULT_MODELS.get(provider, ""),
        llm_timeout=float(os.getenv("FAILFIX_LLM_TIMEOUT") or "60"),
        repository=os.getenv("GITHUB_REPOSITORY") or None,
        event_path=os.getenv("GITHUB_EVENT_PATH"),
        api_url=os.getenv("GITHUB_API_URL") or "https://api.github.com",
        context_lines=int(os.getenv("FAILFIX_CONTEXT_LINES") or "30"),
        max_log_chars=int(os.getenv("FAILFIX_MAX_LOG_CHARS") or "12000"),
        auto_rerun=_env_bool("FAILFIX_AUTO_RERUN", os.getenv("INPUT_AUTO_RERUN"), True),
        rerun_wait_minutes=float(os.getenv("FAILFIX_RERUN_TIMEOUT_MIN") or os.getenv("INPUT_RERUN_TIMEOUT_MIN") or "20"),
        poll_seconds=float(os.getenv("FAILFIX_POLL_SECONDS") or "20"),
        flip_window=int(os.getenv("FAILFIX_FLIP_WINDOW") or "20"),
        history_db=os.getenv("FAILFIX_HISTORY_DB") or "data/failfix_history.db",
        provider=provider,
        groq_api_key=os.getenv("GROQ_API_KEY") or os.getenv("INPUT_GROQ_API_KEY") or None,
    )


def _env_bool(name: str, fallback: str | None, default: bool) -> bool:
    """Read a yes/no setting: 'false', '0', 'no' and 'off' mean False."""
    value = os.getenv(name) or fallback
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() not in ("false", "0", "no", "off")
