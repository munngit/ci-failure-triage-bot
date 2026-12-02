"""End-to-end tests of the whole pipeline with GitHub and Claude faked."""

import json

import responses

from failfix import main as failfix_main
from failfix.main import failed_step_name, run_action

from .conftest import load_fixture

API = "https://api.github.com/repos/student/demo"


def _write_event(tmp_path, conclusion="failure", pull_requests=None):
    event = {"workflow_run": {
        "id": 100, "head_sha": "abc1234567", "conclusion": conclusion, "run_attempt": 1,
        "html_url": "https://github.com/student/demo/actions/runs/100",
        "pull_requests": pull_requests if pull_requests is not None else [{"number": 7}],
    }}
    path = tmp_path / "event.json"
    path.write_text(json.dumps(event), encoding="utf-8")
    return str(path)


def _mock_failed_run():
    responses.get(f"{API}/actions/runs/100/jobs", json={"jobs": [{
        "id": 1, "name": "tests", "conclusion": "failure", "html_url": "https://x/job/1",
        "steps": [{"name": "Checkout", "conclusion": "success"},
                  {"name": "Run pytest", "conclusion": "failure"}],
    }]})
    responses.get(f"{API}/actions/jobs/1/logs", body=load_fixture("test.txt"))


@responses.activate
def test_full_pipeline_posts_one_comment_with_regex_fallback(config, tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary.md"))
    config.event_path = _write_event(tmp_path)
    config.anthropic_api_key = None      # forces the regex fallback
    _mock_failed_run()
    responses.get(f"{API}/issues/7/comments", json=[])
    posted = responses.post(f"{API}/issues/7/comments", json={"id": 1, "html_url": "https://x/c/1"})

    assert run_action(config) == 0
    body = json.loads(posted.calls[0].request.body)["body"]
    assert "<!-- failfix:run-100 -->" in body
    assert "**What broke:** `test`" in body
    assert "Classified by regex fallback" in body
    assert "step: _Run pytest_" in body
    assert "FailFix report" in (tmp_path / "summary.md").read_text(encoding="utf-8")


@responses.activate
def test_pr_is_looked_up_when_event_has_none(config, tmp_path):
    config.event_path = _write_event(tmp_path, pull_requests=[])
    config.anthropic_api_key = None
    _mock_failed_run()
    responses.get(f"{API}/commits/abc1234567/pulls", json=[{"number": 8, "state": "open"}])
    responses.get(f"{API}/issues/8/comments", json=[])
    posted = responses.post(f"{API}/issues/8/comments", json={"id": 2})
    assert run_action(config) == 0
    assert len(posted.calls) == 1


@responses.activate
def test_no_pr_means_no_comment(config, tmp_path):
    config.event_path = _write_event(tmp_path, pull_requests=[])
    config.anthropic_api_key = None
    _mock_failed_run()
    responses.get(f"{API}/commits/abc1234567/pulls", json=[])
    assert run_action(config) == 0   # report only goes to the job summary / log


@responses.activate
def test_successful_run_is_ignored(config, tmp_path):
    config.event_path = _write_event(tmp_path, conclusion="success")
    assert run_action(config) == 0
    assert len(responses.calls) == 0


def test_missing_event_file_is_an_error(config):
    config.event_path = None
    assert run_action(config) == 1


def test_failed_step_name():
    job = {"steps": [{"name": "a", "conclusion": "success"}, {"name": "b", "conclusion": "failure"}]}
    assert failed_step_name(job) == "b"
    assert failed_step_name({}) is None


def test_local_mode_prints_comment(capsys, monkeypatch, tmp_path):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    log = tmp_path / "x.txt"
    log.write_text(load_fixture("syntax.txt"), encoding="utf-8")
    assert failfix_main.main(["--log-file", str(log)]) == 0
    out = capsys.readouterr().out
    assert "`syntax`" in out
    assert "regex fallback" in out


def test_local_mode_json(capsys, monkeypatch, tmp_path):
    log = tmp_path / "x.txt"
    log.write_text(load_fixture("timeout.txt"), encoding="utf-8")
    assert failfix_main.main(["--log-file", str(log), "--regex-only", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["category"] == "timeout"
