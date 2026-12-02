"""Shared helpers for all tests."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from failfix.config import Config

FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


@pytest.fixture
def config() -> Config:
    """A Config with fake values; no real secrets are ever used in tests."""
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
    )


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
