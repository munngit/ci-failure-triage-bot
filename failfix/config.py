"""Settings, read from environment variables (GitHub Secrets in Actions, .env locally)."""

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"

CATEGORIES = ("dependency", "test", "syntax", "timeout", "configuration", "other")

# Used verbatim in flaky.py, the README and the PR comment.
FLAKY_RULE = (
    "A test is FLAKY if, on the same commit SHA, the same job failed on one run "
    "attempt and then passed when re-run, with no code change in between."
)

DEFAULT_PROVIDER = "groq"
DEFAULT_MODELS = {
    "groq": "openai/gpt-oss-120b",
    "anthropic": "claude-opus-5-5",
}


@dataclass
class Config:
    github_token: str | None
    anthropic_api_key: str | None
    model: str
    llm_timeout: float          # seconds before falling back to regex
    repository: str | None      # owner/repo
    event_path: str | None      # GITHUB_EVENT_PATH
    api_url: str
    context_lines: int          # context kept before each error line
    max_log_chars: int          # size cap of the section sent to the LLM
    auto_rerun: bool = True
    rerun_wait_minutes: float = 20      # 0 = do not wait for the re-run
    poll_seconds: float = 20
    flip_window: int = 20               # recent runs checked for fail->pass flips
    history_db: str = "data/failfix_history.db"
    provider: str = DEFAULT_PROVIDER    # groq or anthropic
    groq_api_key: str | None = None


def load_env_file() -> None:
    """Load .env if present; variables already set take priority."""
    load_dotenv(ENV_FILE, override=False)


def load_config() -> Config:
    """Build a Config from the environment. Blank values use the defaults."""
    load_env_file()
    provider = (os.getenv("FAILFIX_PROVIDER") or os.getenv("INPUT_PROVIDER") or DEFAULT_PROVIDER).strip().lower()
    return Config(
        # Docker actions receive inputs as INPUT_<NAME>.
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
    """'false', '0', 'no' and 'off' are False; blank uses the default."""
    value = os.getenv(name) or fallback
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() not in ("false", "0", "no", "off")
