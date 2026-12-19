"""Tests for the Groq provider. Groq is always faked (FakeGroq), never called."""

import json

import groq
import httpx  # the HTTP library used inside the Groq SDK (only to build fake errors)
import pytest

from failfix.classifier_llm import MAX_RETRY_WAIT, OUTPUT_SCHEMA, classify_with_llm
from failfix.log_extractor import extract_failure_section

from .conftest import FakeGroq, load_fixture

SECTION = extract_failure_section(load_fixture("dependency.txt"))
GOOD_REPLY = {
    "category": "dependency",
    "explanation": "The package totally-made-up-pkg==9.9.9 does not exist on PyPI.",
    "evidence_lines": ["ERROR: No matching distribution found for totally-made-up-pkg==9.9.9"],
    "suggested_fix": "Remove the package from requirements.txt or fix its name.",
}
REQUEST = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")


def _response(status: int, headers=None):
    return httpx.Response(status, headers=headers, request=REQUEST)


def _rate_limit(retry_after: str | None = None):
    headers = {"retry-after": retry_after} if retry_after else None
    return groq.RateLimitError("slow down", response=_response(429, headers), body=None)


@pytest.fixture(autouse=True)
def sleeps(monkeypatch):
    """Record the waits instead of really sleeping."""
    waits = []
    monkeypatch.setattr("failfix.classifier_llm.time.sleep", waits.append)
    return waits


def test_valid_reply_is_used(groq_config):
    result = classify_with_llm(SECTION, groq_config, client=FakeGroq(json.dumps(GOOD_REPLY)))
    assert result.method == "llm"
    assert result.category == "dependency"
    assert result.fallback_reason is None
    assert result.evidence_lines == GOOD_REPLY["evidence_lines"]


def test_request_uses_strict_schema(groq_config):
    client = FakeGroq(json.dumps(GOOD_REPLY))
    classify_with_llm(SECTION, groq_config, client=client)
    sent = client.calls[0]
    assert sent["model"] == "openai/gpt-oss-120b"
    assert sent["response_format"]["json_schema"]["strict"] is True
    assert sent["response_format"]["json_schema"]["schema"] == OUTPUT_SCHEMA
    assert sent["reasoning_effort"] == "low"
    assert [m["role"] for m in sent["messages"]] == ["system", "user"]
    assert sent["messages"][1]["content"].startswith("<log>")


def test_reasoning_effort_is_not_sent_to_other_models(groq_config):
    groq_config.model = "some/other-model"
    client = FakeGroq(json.dumps(GOOD_REPLY))
    classify_with_llm(SECTION, groq_config, client=client)
    assert "reasoning_effort" not in client.calls[0]


def test_real_client_gets_key_and_timeout(groq_config, monkeypatch):
    created = {}

    def fake_constructor(**kwargs):
        created.update(kwargs)
        return FakeGroq(json.dumps(GOOD_REPLY))

    monkeypatch.setattr("failfix.classifier_llm.groq.Groq", fake_constructor)
    assert classify_with_llm(SECTION, groq_config).method == "llm"
    assert created == {"api_key": "test-groq-key", "timeout": 5, "max_retries": 0}


# ---- rate limits (HTTP 429) ---------------------------------------------------

def test_429_is_retried_using_retry_after(groq_config, sleeps):
    client = FakeGroq(json.dumps(GOOD_REPLY), errors=[_rate_limit("3")])
    assert classify_with_llm(SECTION, groq_config, client=client).method == "llm"
    assert sleeps == [3.0]
    assert len(client.calls) == 2


def test_429_three_times_falls_back(groq_config, sleeps):
    client = FakeGroq(errors=[_rate_limit(), _rate_limit(), _rate_limit()])
    result = classify_with_llm(SECTION, groq_config, client=client)
    assert result.method == "regex"
    assert "rate limit" in result.fallback_reason
    assert sleeps == [2.0, 4.0]
    assert len(client.calls) == 3


def test_429_with_a_long_wait_falls_back_at_once(groq_config, sleeps):
    client = FakeGroq(errors=[_rate_limit(str(MAX_RETRY_WAIT + 1))])
    result = classify_with_llm(SECTION, groq_config, client=client)
    assert result.method == "regex"
    assert sleeps == []
    assert len(client.calls) == 1


def test_daily_limit_is_named_and_not_retried(groq_config, sleeps):
    message = "Rate limit reached for model `m` on tokens per day (TPD): Limit 200000, Used 199990, Requested 3000."
    error = groq.RateLimitError(message, response=_response(429, {"retry-after": "5"}), body=None)
    result = classify_with_llm(SECTION, groq_config, client=FakeGroq(errors=[error]))
    assert result.method == "regex"
    assert result.fallback_reason == "LLM daily limit reached"
    assert sleeps == []


# ---- every other fallback path --------------------------------------------------

def test_no_api_key_falls_back(groq_config):
    groq_config.groq_api_key = None
    groq_config.anthropic_api_key = "a Claude key must not be used for Groq"
    result = classify_with_llm(SECTION, groq_config)
    assert result.method == "regex"
    assert "no GROQ_API_KEY" in result.fallback_reason


def test_unknown_provider_falls_back(groq_config):
    groq_config.provider = "gemini"
    result = classify_with_llm(SECTION, groq_config)
    assert result.method == "regex"
    assert "unknown FAILFIX_PROVIDER 'gemini'" in result.fallback_reason


@pytest.mark.parametrize("client, reason_part", [
    (FakeGroq("Sure! It is a dependency issue."), "not valid JSON"),
    (FakeGroq(json.dumps(dict(GOOD_REPLY, category="network"))), "unknown category"),
    (FakeGroq("{}"), "missing key"),
    (FakeGroq(None), "no text"),
    (FakeGroq("{", finish_reason="length"), "cut off"),
    (FakeGroq("", refusal="I can't help"), "declined"),
])
def test_bad_replies_fall_back(groq_config, client, reason_part):
    result = classify_with_llm(SECTION, groq_config, client=client)
    assert result.method == "regex"
    assert reason_part in result.fallback_reason


@pytest.mark.parametrize("error, reason_part", [
    (groq.APITimeoutError(request=REQUEST), "timed out"),
    (groq.APIConnectionError(request=REQUEST), "could not connect"),
    (groq.AuthenticationError("bad key", response=_response(401), body=None), "GROQ_API_KEY was rejected"),
    (groq.NotFoundError("no such model", response=_response(404), body=None), "HTTP 404"),
    (groq.InternalServerError("oops", response=_response(500), body=None), "HTTP 500"),
    (RuntimeError("something odd"), "unexpected error"),
])
def test_api_errors_fall_back(groq_config, error, reason_part):
    result = classify_with_llm(SECTION, groq_config, client=FakeGroq(errors=[error]))
    assert result.method == "regex"
    assert result.category == "dependency"
    assert reason_part in result.fallback_reason


def test_invented_evidence_is_replaced_with_real_lines(groq_config):
    reply = dict(GOOD_REPLY, evidence_lines=["ImportError: this line is not in the log"])
    result = classify_with_llm(SECTION, groq_config, client=FakeGroq(json.dumps(reply)))
    assert result.method == "llm"
    assert all(line in SECTION for line in result.evidence_lines)
