"""Tests for the LLM classifier. Claude is always faked (FakeClaude), never called."""

import json

import anthropic
import httpx2  # the HTTP library used inside the Anthropic SDK (only to build fake errors)
import pytest

from failfix.classifier_llm import (
    OUTPUT_SCHEMA,
    LLMOutputError,
    classify_with_llm,
    parse_llm_json,
    validate_llm_output,
)
from failfix.log_extractor import extract_failure_section

from .conftest import FakeClaude, load_fixture

SECTION = extract_failure_section(load_fixture("dependency.txt"))
GOOD_REPLY = {
    "category": "dependency",
    "explanation": "The package totally-made-up-pkg==9.9.9 does not exist on PyPI.",
    "evidence_lines": ["ERROR: No matching distribution found for totally-made-up-pkg==9.9.9"],
    "suggested_fix": "Remove the package from requirements.txt or fix its name.",
}


def _fake_request():
    return httpx2.Request("POST", "https://api.anthropic.com/v1/messages")


def _fake_response(status: int):
    return httpx2.Response(status, request=_fake_request())


# ---- the happy path ---------------------------------------------------------

def test_valid_reply_is_used(config):
    claude = FakeClaude(reply=json.dumps(GOOD_REPLY))
    result = classify_with_llm(SECTION, config, client=claude)
    assert result.method == "llm"
    assert result.category == "dependency"
    assert result.fallback_reason is None
    assert result.evidence_lines == GOOD_REPLY["evidence_lines"]


def test_request_uses_model_schema_and_wraps_log(config):
    claude = FakeClaude(reply=json.dumps(GOOD_REPLY))
    classify_with_llm(SECTION, config, client=claude)
    sent = claude.calls[0]
    assert sent["model"] == "test-model"
    assert sent["output_config"]["format"]["schema"] == OUTPUT_SCHEMA
    assert sent["messages"][0]["content"].startswith("<log>")


def test_code_fenced_json_is_accepted():
    assert parse_llm_json("```json\n{\"a\": 1}\n```") == {"a": 1}


def test_category_case_is_normalised():
    reply = dict(GOOD_REPLY, category="Dependency")
    assert validate_llm_output(reply, SECTION).category == "dependency"


# ---- every fallback path ----------------------------------------------------

def test_no_api_key_falls_back_to_regex(config):
    config.anthropic_api_key = None
    result = classify_with_llm(SECTION, config)
    assert result.method == "regex"
    assert result.category == "dependency"
    assert "no ANTHROPIC_API_KEY" in result.fallback_reason


def test_bad_json_falls_back(config):
    result = classify_with_llm(SECTION, config, client=FakeClaude(reply="Sure! It is a dependency issue."))
    assert result.method == "regex"
    assert "not valid JSON" in result.fallback_reason


def test_unknown_category_falls_back(config):
    reply = json.dumps(dict(GOOD_REPLY, category="network"))
    result = classify_with_llm(SECTION, config, client=FakeClaude(reply=reply))
    assert result.method == "regex"
    assert "unknown category" in result.fallback_reason


def test_missing_key_falls_back(config):
    reply = {k: v for k, v in GOOD_REPLY.items() if k != "suggested_fix"}
    result = classify_with_llm(SECTION, config, client=FakeClaude(reply=json.dumps(reply)))
    assert result.method == "regex"
    assert "suggested_fix" in result.fallback_reason


def test_refusal_falls_back(config):
    claude = FakeClaude(reply="", stop_reason="refusal")
    result = classify_with_llm(SECTION, config, client=claude)
    assert result.method == "regex"
    assert "declined" in result.fallback_reason


@pytest.mark.parametrize("error, reason_part", [
    (anthropic.APITimeoutError(request=_fake_request()), "timed out"),
    (anthropic.APIConnectionError(request=_fake_request()), "could not connect"),
    (anthropic.AuthenticationError("bad key", response=_fake_response(401), body=None), "rejected"),
    (anthropic.RateLimitError("slow down", response=_fake_response(429), body=None), "rate limit"),
    (anthropic.InternalServerError("oops", response=_fake_response(500), body=None), "HTTP 500"),
    (RuntimeError("something odd"), "unexpected error"),
])
def test_api_errors_fall_back(config, error, reason_part):
    result = classify_with_llm(SECTION, config, client=FakeClaude(error=error))
    assert result.method == "regex"
    assert result.category == "dependency"
    assert reason_part in result.fallback_reason


def test_empty_section_falls_back_without_calling_llm(config):
    claude = FakeClaude(reply=json.dumps(GOOD_REPLY))
    result = classify_with_llm("   ", config, client=claude)
    assert result.method == "regex"
    assert claude.calls == []


# ---- the anti-hallucination check ---------------------------------------------

def test_invented_evidence_is_replaced_with_real_lines(config):
    reply = dict(GOOD_REPLY, evidence_lines=["ImportError: this line is not in the log"])
    result = classify_with_llm(SECTION, config, client=FakeClaude(reply=json.dumps(reply)))
    assert result.method == "llm"                      # the category is still from the LLM
    assert all(line in SECTION for line in result.evidence_lines)
    assert "regex" in result.extra["evidence_source"]


def test_partly_invented_evidence_keeps_only_real_lines():
    reply = dict(GOOD_REPLY, evidence_lines=[GOOD_REPLY["evidence_lines"][0], "made up"])
    result = validate_llm_output(reply, SECTION)
    assert result.evidence_lines == GOOD_REPLY["evidence_lines"]


def test_non_list_evidence_is_rejected():
    with pytest.raises(LLMOutputError):
        validate_llm_output(dict(GOOD_REPLY, evidence_lines="one line"), SECTION)
