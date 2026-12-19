"""Tests for loading settings from the .env file."""

import os
from pathlib import Path
from unittest.mock import patch

import pytest

from failfix.config import DEFAULT_MODELS, load_config

EXAMPLE = Path(__file__).parent.parent / ".env.example"


@pytest.fixture(autouse=True)
def clean_environment():
    """Start with no variables set, and undo whatever load_dotenv adds."""
    with patch.dict(os.environ, {}, clear=True):
        yield


def use_env_file(monkeypatch, path):
    monkeypatch.setattr("failfix.config.ENV_FILE", path)


def test_values_are_loaded_from_env_file(monkeypatch, tmp_path):
    env = tmp_path / ".env"
    env.write_text("GITHUB_TOKEN=from-file\nFAILFIX_CONTEXT_LINES=7\n", encoding="utf-8")
    use_env_file(monkeypatch, env)
    config = load_config()
    assert config.github_token == "from-file"
    assert config.context_lines == 7


def test_existing_variables_win_over_env_file(monkeypatch, tmp_path):
    env = tmp_path / ".env"
    env.write_text("GITHUB_TOKEN=from-file\n", encoding="utf-8")
    use_env_file(monkeypatch, env)
    monkeypatch.setenv("GITHUB_TOKEN", "from-shell")
    assert load_config().github_token == "from-shell"


def test_blank_example_file_gives_the_defaults(monkeypatch):
    defaults = load_config()
    use_env_file(monkeypatch, EXAMPLE)
    config = load_config()
    assert "FAILFIX_LLM_TIMEOUT" in os.environ   # the file really was loaded
    assert config == defaults
    assert config.provider == "groq"
    assert config.model == DEFAULT_MODELS["groq"]
    assert config.groq_api_key is None
    assert config.github_token is None and config.anthropic_api_key is None


def test_anthropic_provider_gets_its_own_default_model(monkeypatch):
    monkeypatch.setenv("FAILFIX_PROVIDER", "Anthropic")
    config = load_config()
    assert config.provider == "anthropic"
    assert config.model == DEFAULT_MODELS["anthropic"]


def test_action_inputs_are_read(monkeypatch):
    monkeypatch.setenv("FAILFIX_PROVIDER", "")     # action.yml passes empty inputs as ""
    monkeypatch.setenv("INPUT_GROQ_API_KEY", "from-input")
    config = load_config()
    assert config.provider == "groq"
    assert config.groq_api_key == "from-input"


def test_model_override_wins(monkeypatch):
    monkeypatch.setenv("FAILFIX_MODEL", "openai/gpt-oss-20b")
    assert load_config().model == "openai/gpt-oss-20b"
