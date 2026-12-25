from failfix.classifier_regex import Classification
from failfix.comment import FLAKY_NOT_CHECKED, JobReport, build_records, render_comment
from failfix.config import FLAKY_RULE
from failfix.flaky import JobVerdict, Verdict
from failfix.history import decode_data_block
from failfix.github_client import comment_marker


def _classification(**overrides):
    base = dict(
        category="test",
        explanation="test_multiply expected 13 but got 12.",
        evidence_lines=["E       assert 12 == 13"],
        suggested_fix="Fix the expected value in the test.",
        method="llm",
    )
    base.update(overrides)
    return Classification(**base)


def test_comment_has_marker_header_and_all_parts():
    report = JobReport("tests", _classification(), failed_step="Run pytest", job_url="https://x/job/1")
    body = render_comment(42, [report], head_sha="abc1234def", run_url="https://x/run/42",
                          attempt=1, model="claude-opus-5-5")
    assert body.startswith(comment_marker(42))
    assert "### 🔧 FailFix report" in body
    assert "commit `abc1234`" in body
    assert "**What broke:** `test`" in body
    assert "E       assert 12 == 13" in body
    assert "**Suggested fix:** Fix the expected value" in body
    assert FLAKY_NOT_CHECKED in body
    assert "Classified by: LLM (claude-opus-5-5) · fallback if the LLM fails: regex" in body
    assert "(fallback: regex)" not in body
    assert "step: _Run pytest_" in body


def test_regex_fallback_is_stated_clearly():
    report = JobReport("tests", _classification(method="regex", fallback_reason="no ANTHROPIC_API_KEY set"))
    body = render_comment(1, [report])
    assert "Classified by regex fallback" in body
    assert "no ANTHROPIC_API_KEY set" in body


def test_one_section_per_failed_job():
    reports = [JobReport("tests", _classification()), JobReport("lint", _classification(category="syntax"))]
    body = render_comment(1, reports)
    assert body.count("#### ❌ Job") == 2


def test_backticks_in_evidence_do_not_break_the_code_block():
    report = JobReport("tests", _classification(evidence_lines=["weird ``` line"]))
    body = render_comment(1, [report])
    assert "````text" in body


def test_no_failed_jobs_message():
    assert "No failed jobs" in render_comment(1, [])


def test_flaky_verdict_slot_is_used_when_given():
    report = JobReport("tests", _classification(), flaky_verdict="🟡 FLAKY — passed on re-run")
    assert "🟡 FLAKY" in render_comment(1, [report])


def test_verdict_icons_and_reason():
    for verdict, icon in [(Verdict.FLAKY, "🟡 FLAKY"), (Verdict.REAL, "🔴 REAL FAILURE"),
                          (Verdict.PENDING, "⏳ PENDING")]:
        report = JobReport("tests", _classification(), flaky_verdict=JobVerdict(verdict, "because."))
        assert f"**Real or flaky:** {icon} — because." in render_comment(1, [report])


def test_rule_is_quoted_word_for_word():
    assert FLAKY_RULE in render_comment(1, [JobReport("tests", _classification())])


def test_flip_history_line_only_when_checked():
    assert "flipped" not in render_comment(1, [JobReport("tests", _classification())])
    body = render_comment(1, [JobReport("tests", _classification(), flips=3)])
    assert "flipped fail→pass on 3 other run(s) in the last 20 runs" in body
    assert "not used for the verdict" in body


def test_hidden_data_block_round_trip():
    report = JobReport("tests", _classification(method="regex", fallback_reason="no key"),
                       flaky_verdict=JobVerdict(Verdict.FLAKY, "x"))
    records = build_records("student/demo", 9, [report], "abc", "https://x/run/9", 2)
    body = render_comment(9, [report], records=records)
    data = decode_data_block(body)
    assert data[0]["verdict"] == "FLAKY"
    assert data[0]["classifier"] == "regex-fallback"
    assert data[0]["category"] == "test"


def test_long_comment_is_truncated_but_keeps_data_block():
    report = JobReport("tests", _classification(explanation="x" * 70000))
    records = build_records("r/r", 1, [report], None, None, 1)
    body = render_comment(1, [report], records=records)
    assert len(body) < 65536
    assert "comment truncated" in body
    assert decode_data_block(body)[0]["job_name"] == "tests"
