"""Shared helpers for all tests."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from failfix.config import Config

FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


@pytest.fixture(autouse=True)
def no_real_env_file(monkeypatch, tmp_path):
    """Never use the developer's real .env or API keys in tests."""
    monkeypatch.setattr("failfix.config.ENV_FILE", tmp_path / "missing.env")
    for name in ("GROQ_API_KEY", "ANTHROPIC_API_KEY", "FAILFIX_PROVIDER", "FAILFIX_MODEL"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def config(tmp_path) -> Config:
    """A Config with fake values; no real secrets are ever used in tests.

    rerun_wait_minutes=0 means "start the re-run but don't wait for it", so
    tests never sleep; tests that check the waiting set it themselves.
    """
    return Config(
        github_token="test-token",
        anthropic_api_key="test-key",
        model="test-model",
        llm_timeout=5,
        repository="student/demo",
        event_path=None,
        api_url="https://api.github.com",
        context_lines=30,
        max_log_chars=12000,
        rerun_wait_minutes=0,
        poll_seconds=0,
        history_db=str(tmp_path / "history.db"),
        provider="anthropic",
    )


@pytest.fixture
def groq_config(config) -> Config:
    """The same fake Config, but using Groq."""
    config.provider = "groq"
    config.groq_api_key = "test-groq-key"
    config.anthropic_api_key = None
    config.model = "openai/gpt-oss-120b"
    return config


class FakeClaude:
    """Stands in for anthropic.Anthropic so tests never call the real API.

    `reply` is the text Claude "returns"; `error` is an exception to raise instead.
    """

    def __init__(self, reply: str = "", error: Exception | None = None, stop_reason: str = "end_turn"):
        self.calls = []
        self.messages = SimpleNamespace(create=self._create)
        self._reply, self._error, self._stop = reply, error, stop_reason

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        if self._error:
            raise self._error
        block = SimpleNamespace(type="text", text=self._reply)
        return SimpleNamespace(content=[block], stop_reason=self._stop)


class FakeGroq:
    """Stands in for groq.Groq so tests never call the real API.

    `errors` are raised one per call, in order; after that, `reply` is returned.
    """

    def __init__(self, reply: str | None = "", errors=(), finish_reason: str = "stop", refusal: str | None = None):
        self.calls = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))
        self._reply, self._errors = reply, list(errors)
        self._finish, self._refusal = finish_reason, refusal

    def _create(self, **kwargs):
        self.calls.append(kwargs)
        if self._errors:
            raise self._errors.pop(0)
        message = SimpleNamespace(content=self._reply, refusal=self._refusal)
        return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason=self._finish)])
