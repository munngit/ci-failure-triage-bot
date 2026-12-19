"""Tests for the flaky rule (failfix/flaky.py). Pure functions, no network."""

from failfix import flaky
from failfix.config import FLAKY_RULE
from failfix.flaky import Verdict, compare_attempts, count_flips, should_rerun

SHA = "abc1234567"


def job(name="tests", conclusion="failure", status="completed", step="Run pytest"):
    steps = [{"name": step, "conclusion": conclusion}] if step else []
    return {"name": name, "status": status, "conclusion": conclusion, "steps": steps}


def test_rule_is_word_for_word_in_code_and_docstring():
    assert FLAKY_RULE == ("A test is FLAKY if, on the same commit SHA, the same job failed on one run "
                          "attempt and then passed when re-run, with no code change in between.")
    docstring = " ".join(flaky.__doc__.split())
    assert FLAKY_RULE in docstring


def test_failed_then_passed_is_flaky():
    v = compare_attempts([job()], [job(conclusion="success")], 1, 2, SHA, SHA)["tests"]
    assert v.verdict is Verdict.FLAKY
    assert "abc1234" in v.reason and "attempt 1" in v.reason and "attempt 2" in v.reason


def test_failed_twice_same_step_is_real():
    v = compare_attempts([job()], [job()], 1, 2, SHA, SHA)["tests"]
    assert v.verdict is Verdict.REAL
    assert "same step" in v.reason


def test_failed_twice_different_step_is_real_and_says_so():
    v = compare_attempts([job()], [job(step="Install dependencies")], 1, 2, SHA, SHA)["tests"]
    assert v.verdict is Verdict.REAL
    assert "different step" in v.reason


def test_timed_out_counts_as_failure():
    v = compare_attempts([job(conclusion="timed_out")], [job(conclusion="success")], 1, 2, SHA, SHA)["tests"]
    assert v.verdict is Verdict.FLAKY


def test_rerun_not_finished_is_pending():
    assert compare_attempts([job()], [job(status="in_progress", conclusion=None)], 1, 2, SHA, SHA)[
        "tests"].verdict is Verdict.PENDING
    assert compare_attempts([job()], [], 1, 2, SHA, SHA)["tests"].verdict is Verdict.PENDING


def test_cancelled_rerun_cannot_decide():
    v = compare_attempts([job()], [job(conclusion="cancelled")], 1, 2, SHA, SHA)["tests"]
    assert v.verdict is Verdict.NOT_CHECKED


def test_different_commit_breaks_the_rule():
    v = compare_attempts([job()], [job(conclusion="success")], 1, 2, SHA, "different")["tests"]
    assert v.verdict is Verdict.NOT_CHECKED


def test_only_failed_jobs_get_a_verdict_and_jobs_match_by_name():
    first = [job("lint", "success"), job("tests"), job("flaky-test")]
    second = [job("lint", "success"), job("tests"), job("flaky-test", "success")]
    verdicts = compare_attempts(first, second, 1, 2, SHA, SHA)
    assert set(verdicts) == {"tests", "flaky-test"}
    assert verdicts["tests"].verdict is Verdict.REAL
    assert verdicts["flaky-test"].verdict is Verdict.FLAKY


def test_should_rerun_only_once():
    assert should_rerun(1) is True
    assert should_rerun(2) is False


def test_count_flips():
    runs = [
        [[job()], [job(conclusion="success")]],                       # flip
        [[job()], [job()], [job(conclusion="success")]],              # flip on attempt 2 -> 3 (counted once)
        [[job()], [job()]],                                           # real failure, no flip
        [[job(conclusion="success")], [job()]],                       # pass -> fail is not a flip
        [[job("other")], [job("other", "success")]],                  # different job
    ]
    assert count_flips(runs, "tests") == 2
    assert count_flips([], "tests") == 0
