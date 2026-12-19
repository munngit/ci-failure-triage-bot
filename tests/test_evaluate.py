"""Tests for eval/evaluate.py. The LLM is always faked and nothing really sleeps."""

import csv
import importlib.util
from pathlib import Path

import pytest

from failfix.classifier_llm import DAILY_LIMIT_REASON, RATE_LIMIT_REASON
from failfix.classifier_regex import Classification

from .conftest import load_fixture

# eval/ is a folder of scripts, not a package, so load the file directly.
_spec = importlib.util.spec_from_file_location("evaluate", Path(__file__).parent.parent / "eval" / "evaluate.py")
ev = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ev)


class FakeLLM:
    """Replaces classify_with_llm. Each item is a category, or a fallback reason to fail with."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), 0

    def __call__(self, section, config):
        self.calls += 1
        answer = self.answers.pop(0)
        if answer in ev.CATEGORIES:
            return Classification(answer, "why", ["line"], "fix", method="llm")
        return Classification("other", "why", ["line"], "fix", fallback_reason=answer)


@pytest.fixture
def run(tmp_path, monkeypatch):
    """Set up two labelled logs and one unlabelled; return a function that runs main()."""
    monkeypatch.setenv("GROQ_API_KEY", "test-key")
    logs = tmp_path / "logs"
    logs.mkdir()
    for name in ("dependency", "test", "syntax"):
        (logs / f"{name}.txt").write_text(load_fixture(f"{name}.txt"), encoding="utf-8")
    (tmp_path / "labels.csv").write_text(
        "log_id,repo,run_url,true_category,labeller,notes\n"
        "dependency,r,u,dependency,M,\ntest,r,u,Test,M,\nsyntax,r,u,,,\n", encoding="utf-8")

    def _run(llm):
        monkeypatch.setattr(ev, "classify_with_llm", llm)
        run.sleeps = []
        monkeypatch.setattr(ev.time, "sleep", run.sleeps.append)
        return ev.main(["--labels", str(tmp_path / "labels.csv"), "--logs", str(logs), "--out", str(tmp_path),
                        "--flaky", str(tmp_path / "flaky.csv"), "--targeted", str(tmp_path / "targeted.txt"),
                        "--cache", str(tmp_path / "cache" / "c.json"), "--tpm", "1000000"])

    run = _run
    run.sleeps = []
    run.dir = tmp_path
    return run


# ---- cache -----------------------------------------------------------------------

def test_second_run_uses_the_cache(run, capsys):
    assert run(FakeLLM("dependency", "test")) == 0
    again = FakeLLM()
    assert run(again) == 0
    assert again.calls == 0
    out = capsys.readouterr().out
    assert "LLM, cached" in out
    assert "Classified by LLM: 2 of 2" in out
    assert "Skipping 1 logs" in out


def test_fallbacks_are_reported_and_retried(run, capsys):
    assert run(FakeLLM("dependency", "LLM API error (HTTP 500)")) == 0
    out = capsys.readouterr().out
    assert "Classified by LLM: 1 of 2" in out
    assert "Classified by regex fallback: 1 of 2" in out
    assert "Fallback reason: LLM API error (HTTP 500) (1)" in out
    retry = FakeLLM("test")
    assert run(retry) == 0
    assert retry.calls == 1


def test_cache_key_depends_on_log_and_model(groq_config):
    first = ev.cache_key("log", groq_config)
    assert ev.cache_key("other log", groq_config) != first
    groq_config.model = "another-model"
    assert ev.cache_key("log", groq_config) != first


def test_damaged_cache_is_a_clear_error(run, capsys):
    (run.dir / "cache").mkdir()
    (run.dir / "cache" / "c.json").write_text("{oops", encoding="utf-8")
    assert run(FakeLLM()) == 1
    assert "damaged" in capsys.readouterr().out


# ---- limits ----------------------------------------------------------------------

def test_daily_limit_stops_and_the_next_run_continues(run, capsys):
    assert run(FakeLLM("dependency", DAILY_LIMIT_REASON)) == 2
    out = capsys.readouterr().out
    assert "STOPPED: The DAILY API limit is reached." in out
    assert "1 of 2 logs were processed" in out
    assert not (run.dir / "results.md").exists()
    assert not (run.dir / "results.csv").exists()
    tomorrow = FakeLLM("test")
    assert run(tomorrow) == 0
    assert tomorrow.calls == 1


def test_per_minute_limit_pauses_then_succeeds(run):
    assert run(FakeLLM(RATE_LIMIT_REASON, "dependency", "test")) == 0
    assert run.sleeps == [60]


def test_endless_rate_limit_stops_instead_of_using_regex(run, capsys):
    assert run(FakeLLM(*[RATE_LIMIT_REASON] * 3)) == 2
    assert "STOPPED" in capsys.readouterr().out
    assert not (run.dir / "results.md").exists()


@pytest.mark.parametrize("reason", ["GROQ_API_KEY was rejected", "no GROQ_API_KEY set", "LLM API error (HTTP 404)"])
def test_problems_affecting_every_log_stop_at_once(run, capsys, reason):
    llm = FakeLLM(reason)
    assert run(llm) == 1
    assert llm.calls == 1
    assert reason in capsys.readouterr().out


class FakeTime:
    def __init__(self):
        self.now, self.sleeps = 0.0, []

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def test_pacer_respects_tokens_per_minute():
    t = FakeTime()
    pacer = ev.Pacer(rpm=10, tpm=8000, clock=t.clock, sleep=t.sleep)
    pacer.wait(4000)
    t.now = 10
    pacer.wait(4000)
    assert t.sleeps == []
    pacer.wait(4000)              # room again once the first call is 60s old
    assert t.sleeps == [50]


def test_pacer_respects_requests_per_minute():
    t = FakeTime()
    pacer = ev.Pacer(rpm=2, tpm=8000, clock=t.clock, sleep=t.sleep)
    for _ in range(3):
        pacer.wait(1)
    assert t.sleeps == [60]


def test_pacer_lets_one_oversized_call_through():
    t = FakeTime()
    ev.Pacer(rpm=10, tpm=100, clock=t.clock, sleep=t.sleep).wait(5000)
    assert t.sleeps == []


def test_largest_log_fits_in_one_minute(groq_config):
    assert ev.estimate_tokens("x" * (groq_config.max_log_chars + 100)) <= ev.TOKENS_PER_MINUTE


# ---- input and scores ---------------------------------------------------------------

def test_unknown_label_is_an_error(tmp_path):
    labels = tmp_path / "labels.csv"
    labels.write_text("log_id,true_category\na,network\n", encoding="utf-8")
    with pytest.raises(ev.SetupError, match="network"):
        ev.read_labels(labels)


def test_no_labels_or_missing_log_is_an_error(run, capsys):
    (run.dir / "logs" / "test.txt").unlink()
    llm = FakeLLM()
    assert run(llm) == 1
    assert llm.calls == 0         # checked before any API call
    (run.dir / "labels.csv").write_text("log_id,true_category\n", encoding="utf-8")
    assert run(llm) == 1
    assert "No labelled logs" in capsys.readouterr().out


def test_scores():
    results = [{"true_category": t, "failfix": p} for t, p in
               [("test", "test"), ("test", "other"), ("syntax", "syntax"), ("syntax", "syntax")]]
    assert ev.accuracy(results, "failfix") == 0.75
    assert ev.macro_f1(results, "failfix") == pytest.approx((2 / 3 + 1) / 2)


def test_results_csv_holds_no_log_text(run):
    run(FakeLLM("dependency", "test"))
    with (run.dir / "results.csv").open(encoding="utf-8") as f:
        assert csv.DictReader(f).fieldnames == ev.RESULT_COLUMNS
    assert "| FailFix (LLM) | 100.0% | 1.000 |" in (run.dir / "results.md").read_text(encoding="utf-8")


def test_chart_is_written(run):
    run(FakeLLM("dependency", "test"))
    assert (run.dir / "accuracy.png").read_bytes().startswith(b"\x89PNG")
    assert "](accuracy.png)" in (run.dir / "results.md").read_text(encoding="utf-8")


def test_batches_are_reported_separately(run):
    (run.dir / "targeted.txt").write_text("# Why these\n# were added.\ntest\n", encoding="utf-8")
    assert run(FakeLLM("other", "test")) == 0             # the original log wrong, the targeted one right
    text = (run.dir / "results.md").read_text(encoding="utf-8")
    assert "Batches: 1 logs collected generally + 1 targeted logs." in text
    assert "Why these\nwere added." in text
    assert "| Original 1 | 0.0% | 100.0% | 0.000 | 1.000 | 1 | 0 |" in text
    assert "| Full 2 | 50.0% | 100.0% |" in text
    assert "| test | – | – | 1 of 1 | 1 of 1 |" in text


def test_one_batch_has_no_batch_section(run):
    assert run(FakeLLM("dependency", "test")) == 0
    assert "Original batch" not in (run.dir / "results.md").read_text(encoding="utf-8")


# ---- flaky trials -------------------------------------------------------------------

FLAKY_HEADER = "trial,attempt1_result,attempt2_result,failfix_verdict,expected_verdict\n"


def test_flaky_trials_are_scored_from_the_attempts(tmp_path, capsys):
    path = tmp_path / "flaky.csv"
    path.write_text(FLAKY_HEADER + "1,fail,pass,FLAKY,FLAKY\n2,fail,pass,PENDING,PENDING\n"
                    "3,Fail,fail,real failure,\n4,pass,none,none,none\n5,fail,none,NOT CHECKED,\n,,,,\n", encoding="utf-8")
    text = "\n".join(ev.flaky_lines(ev.read_flaky_trials(path)))
    assert "Trials recorded: 5" in text
    assert "| FLAKY | 2 | 1 of 2 |" in text           # the PENDING one counts as a miss
    assert "| REAL FAILURE | 1 | 1 of 1 |" in text
    assert "| none | 1 | 1 of 1 |" in text
    assert "Not scored: 1" in text
    assert "a flaky test that fails twice in a row is called REAL FAILURE" in text
    assert "trial 2: expected_verdict says PENDING" in capsys.readouterr().out


def test_no_flaky_trials(tmp_path):
    path = tmp_path / "flaky.csv"
    path.write_text(FLAKY_HEADER, encoding="utf-8")
    assert "No flaky trials" in ev.flaky_lines(ev.read_flaky_trials(path))[0]


@pytest.mark.parametrize("row", ["1,failed,pass,FLAKY,", "1,fail,pass,MAYBE,"])
def test_bad_flaky_value_stops_before_any_api_call(run, capsys, row):
    (run.dir / "flaky.csv").write_text(FLAKY_HEADER + row + "\n", encoding="utf-8")
    llm = FakeLLM()
    assert run(llm) == 1
    assert llm.calls == 0
    assert "trial 1" in capsys.readouterr().out
