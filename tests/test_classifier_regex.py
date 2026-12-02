import pytest

from failfix.classifier_regex import classify_with_regex
from failfix.config import CATEGORIES
from failfix.log_extractor import extract_failure_section

from .conftest import load_fixture


@pytest.mark.parametrize("category", CATEGORIES)
def test_each_fixture_gets_its_category(category):
    section = extract_failure_section(load_fixture(f"{category}.txt"))
    result = classify_with_regex(section)
    assert result.category == category
    assert result.method == "regex"
    assert result.explanation and result.suggested_fix


@pytest.mark.parametrize("category", CATEGORIES)
def test_evidence_lines_really_come_from_the_log(category):
    section = extract_failure_section(load_fixture(f"{category}.txt"))
    result = classify_with_regex(section)
    assert result.evidence_lines
    for line in result.evidence_lines:
        assert line in section


def test_dependency_explanation_names_the_package():
    result = classify_with_regex("ModuleNotFoundError: No module named 'pandas'")
    assert result.category == "dependency"
    assert "pandas" in result.explanation


def test_specific_detail_is_preferred_over_a_raw_line():
    section = ("ERROR: Could not find a version that satisfies the requirement foo==1\n"
               "ERROR: No matching distribution found for foo==1")
    assert "foo==1." in classify_with_regex(section).explanation
    assert "Could not find" not in classify_with_regex(section).explanation

    pytest_out = "E       assert 7 == 12\nFAILED test_stable.py::test_multiply - assert 7 == 12"
    assert "test_stable.py::test_multiply" in classify_with_regex(pytest_out).explanation


def test_test_failure_names_the_test():
    result = classify_with_regex("FAILED tests/test_x.py::test_a - assert 1 == 2")
    assert result.category == "test"
    assert "tests/test_x.py::test_a" in result.explanation


def test_syntax_beats_test_when_both_appear():
    # A syntax error also makes pytest print an error summary; syntax must win.
    log = "E   SyntaxError: invalid syntax\n=== 1 failed in 0.1s ==="
    assert classify_with_regex(log).category == "syntax"


def test_dependency_beats_test_during_collection():
    log = "E   ModuleNotFoundError: No module named 'requests'\nFAILED test_api.py"
    assert classify_with_regex(log).category == "dependency"


def test_timeout_signal_wins_over_cancellation_only():
    assert classify_with_regex("##[error]The operation was canceled.").category == "timeout"


def test_empty_section_is_other():
    result = classify_with_regex("")
    assert result.category == "other"
    assert result.evidence_lines == []


def test_to_dict_has_required_keys():
    d = classify_with_regex("SyntaxError: bad").to_dict()
    assert {"category", "explanation", "evidence_lines", "suggested_fix", "method"} <= d.keys()
