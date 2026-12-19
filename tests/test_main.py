"""End-to-end tests of the whole pipeline with GitHub and Claude faked.

`responses` intercepts every HTTP call, so nothing ever reaches GitHub.
"""

import json

import responses

from failfix import main as failfix_main
from failfix.github_client import GitHubClient
from failfix.history import decode_data_block, load_records
from failfix.main import failed_step_name, run_action

from .conftest import load_fixture

API = "https://api.github.com/repos/student/demo"
MARKER = "<!-- failfix:run-100 -->"

FAILED_JOB = {
    "id": 1, "name": "tests", "status": "completed", "conclusion": "failure", "html_url": "https://x/job/1",
    "steps": [{"name": "Checkout", "conclusion": "success"}, {"name": "Run pytest", "conclusion": "failure"}],
}
PASSED_JOB = {"id": 2, "name": "tests", "status": "completed", "conclusion": "success", "steps": []}
FAILED_AGAIN = dict(FAILED_JOB, id=3)


def _write_event(tmp_path, conclusion="failure", pull_requests=None, attempt=1, workflow_id=None):
    run = {
        "id": 100, "head_sha": "abc1234567", "conclusion": conclusion, "run_attempt": attempt,
        "html_url": "https://github.com/student/demo/actions/runs/100",
        "pull_requests": pull_requests if pull_requests is not None else [{"number": 7}],
    }
    if workflow_id:
        run["workflow_id"] = workflow_id
    path = tmp_path / "event.json"
    path.write_text(json.dumps({"workflow_run": run}), encoding="utf-8")
    return str(path)


def _mock_attempt(n, jobs):
    responses.get(f"{API}/actions/runs/100/attempts/{n}/jobs", json={"jobs": jobs})


def _mock_log():
    responses.get(f"{API}/actions/jobs/1/logs", body=load_fixture("test.txt"))


def _body(call):
    return json.loads(call.request.body)["body"]


# ---- path (a): attempt 1 failed ------------------------------------------------
@responses.activate
def test_first_failure_classifies_reruns_and_posts_pending(config, tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary.md"))
    config.event_path = _write_event(tmp_path)
    config.anthropic_api_key = None      # forces the regex fallback
    _mock_attempt(1, [FAILED_JOB])
    _mock_log()
    rerun = responses.post(f"{API}/actions/runs/100/rerun-failed-jobs", status=201)
    responses.get(f"{API}/issues/7/comments", json=[])
    posted = responses.post(f"{API}/issues/7/comments", json={"id": 1, "html_url": "https://x/c/1"})

    assert run_action(config) == 0
    assert len(rerun.calls) == 1                       # exactly one automatic re-run
    body = _body(posted.calls[0])
    assert body.startswith(MARKER)
    assert "**What broke:** `test`" in body
    assert "Classified by regex fallback" in body
    assert "step: _Run pytest_" in body
    assert "⏳ PENDING" in body
    assert "A test is FLAKY if, on the same commit SHA" in body
    assert decode_data_block(body)[0]["verdict"] == "PENDING"


@responses.activate
def test_waits_for_rerun_and_edits_same_comment_to_flaky(config, tmp_path):
    config.event_path = _write_event(tmp_path)
    config.anthropic_api_key = None
    config.rerun_wait_minutes = 1
    _mock_attempt(1, [FAILED_JOB])
    _mock_log()
    responses.post(f"{API}/actions/runs/100/rerun-failed-jobs", status=201)
    responses.get(f"{API}/actions/runs/100/attempts/2", json={"status": "completed", "head_sha": "abc1234567"})
    _mock_attempt(2, [PASSED_JOB])
    # First lookup: no comment yet. Second lookup: our PENDING comment exists.
    responses.get(f"{API}/issues/7/comments", json=[])
    responses.get(f"{API}/issues/7/comments", json=[{"id": 55, "body": MARKER + " pending"}])
    posted = responses.post(f"{API}/issues/7/comments", json={"id": 55})
    edited = responses.patch(f"{API}/issues/comments/55", json={"id": 55})

    assert run_action(config) == 0
    assert len(posted.calls) == 1 and len(edited.calls) == 1   # one comment, edited, never duplicated
    final = _body(edited.calls[0])
    assert "🟡 FLAKY" in final
    assert "failed on attempt 1 and passed on re-run (attempt 2)" in final
    assert "re-run: attempt 2" in final
    assert load_records(config.history_db)[0]["verdict"] == "FLAKY"


@responses.activate
def test_rerun_failing_again_is_real_failure(config, tmp_path):
    config.event_path = _write_event(tmp_path)
    config.anthropic_api_key = None
    config.rerun_wait_minutes = 1
    _mock_attempt(1, [FAILED_JOB])
    _mock_log()
    responses.post(f"{API}/actions/runs/100/rerun-failed-jobs", status=201)
    responses.get(f"{API}/actions/runs/100/attempts/2", json={"status": "completed", "head_sha": "abc1234567"})
    _mock_attempt(2, [FAILED_AGAIN])
    responses.get(f"{API}/issues/7/comments", json=[{"id": 55, "body": MARKER}])
    edited = responses.patch(f"{API}/issues/comments/55", json={"id": 55})

    assert run_action(config) == 0
    final = _body(edited.calls[-1])
    assert "🔴 REAL FAILURE" in final
    assert "in the same step (`Run pytest`)" in final


@responses.activate
def test_rerun_not_finished_in_time_stays_pending(config, tmp_path, monkeypatch):
    config.event_path = _write_event(tmp_path)
    config.anthropic_api_key = None
    config.rerun_wait_minutes = 1
    monkeypatch.setattr(GitHubClient, "wait_for_attempt", lambda *a, **k: None)
    _mock_attempt(1, [FAILED_JOB])
    _mock_log()
    responses.post(f"{API}/actions/runs/100/rerun-failed-jobs", status=201)
    responses.get(f"{API}/issues/7/comments", json=[])
    posted = responses.post(f"{API}/issues/7/comments", json={"id": 1})

    assert run_action(config) == 0
    assert len(posted.calls) == 1
    assert "⏳ PENDING" in _body(posted.calls[0])
    assert load_records(config.history_db)[0]["verdict"] == "PENDING"


@responses.activate
def test_rerun_request_refused_says_not_checked(config, tmp_path):
    config.event_path = _write_event(tmp_path)
    config.anthropic_api_key = None
    _mock_attempt(1, [FAILED_JOB])
    _mock_log()
    responses.post(f"{API}/actions/runs/100/rerun-failed-jobs", status=403, json={"message": "forbidden"})
    responses.get(f"{API}/issues/7/comments", json=[])
    posted = responses.post(f"{API}/issues/7/comments", json={"id": 1})

    assert run_action(config) == 0
    body = _body(posted.calls[0])
    assert "⚪ NOT CHECKED" in body and "actions: write" in body


@responses.activate
def test_auto_rerun_can_be_switched_off(config, tmp_path):
    config.event_path = _write_event(tmp_path)
    config.anthropic_api_key = None
    config.auto_rerun = False
    _mock_attempt(1, [FAILED_JOB])
    _mock_log()
    responses.get(f"{API}/issues/7/comments", json=[])
    posted = responses.post(f"{API}/issues/7/comments", json={"id": 1})
    assert run_action(config) == 0
    assert "NOT CHECKED" in _body(posted.calls[0])
    assert not any("rerun" in c.request.url for c in responses.calls)


# ---- path (b): event for attempt 2 -----------------------------------------------
@responses.activate
def test_attempt_two_success_event_gives_flaky_without_new_rerun(config, tmp_path):
    config.event_path = _write_event(tmp_path, conclusion="success", attempt=2)
    config.anthropic_api_key = None
    responses.get(f"{API}/issues/7/comments", json=[])          # already_final check
    _mock_attempt(1, [FAILED_JOB])
    _mock_attempt(2, [PASSED_JOB])
    _mock_log()
    responses.get(f"{API}/issues/7/comments", json=[])
    posted = responses.post(f"{API}/issues/7/comments", json={"id": 1})

    assert run_action(config) == 0
    assert "🟡 FLAKY" in _body(posted.calls[0])
    assert not any("rerun" in c.request.url for c in responses.calls)


@responses.activate
def test_attempt_two_event_skips_when_comment_already_final(config, tmp_path):
    from failfix.history import encode_data_block
    config.event_path = _write_event(tmp_path, conclusion="success", attempt=2)
    done = MARKER + encode_data_block([{"attempt": 2, "verdict": "FLAKY", "job_name": "tests"}])
    responses.get(f"{API}/issues/7/comments", json=[{"id": 55, "body": done}])
    assert run_action(config) == 0
    assert len(responses.calls) == 1     # only the lookup; no logs, no LLM, no edit


# ---- other cases ----------------------------------------------------------------
@responses.activate
def test_pr_is_looked_up_when_event_has_none(config, tmp_path):
    config.event_path = _write_event(tmp_path, pull_requests=[])
    config.anthropic_api_key = None
    config.auto_rerun = False
    _mock_attempt(1, [FAILED_JOB])
    _mock_log()
    responses.get(f"{API}/commits/abc1234567/pulls", json=[{"number": 8, "state": "open"}])
    responses.get(f"{API}/issues/8/comments", json=[])
    posted = responses.post(f"{API}/issues/8/comments", json={"id": 2})
    assert run_action(config) == 0
    assert len(posted.calls) == 1


@responses.activate
def test_no_pr_means_no_comment(config, tmp_path):
    config.event_path = _write_event(tmp_path, pull_requests=[])
    config.anthropic_api_key = None
    config.auto_rerun = False
    _mock_attempt(1, [FAILED_JOB])
    _mock_log()
    responses.get(f"{API}/commits/abc1234567/pulls", json=[])
    assert run_action(config) == 0   # report only goes to the job summary / log
    assert load_records(config.history_db)[0]["job_name"] == "tests"


@responses.activate
def test_flip_history_is_counted_on_other_runs(config, tmp_path):
    config.event_path = _write_event(tmp_path, workflow_id=9)
    config.anthropic_api_key = None
    config.auto_rerun = False
    _mock_attempt(1, [FAILED_JOB])
    _mock_log()
    responses.get(f"{API}/actions/workflows/9/runs", json={"workflow_runs": [
        {"id": 100, "run_attempt": 1},            # this run: skipped
        {"id": 200, "run_attempt": 2},            # flipped fail -> pass
        {"id": 300, "run_attempt": 1},            # never re-run
    ]})
    responses.get(f"{API}/actions/runs/200/attempts/1/jobs", json={"jobs": [FAILED_JOB]})
    responses.get(f"{API}/actions/runs/200/attempts/2/jobs", json={"jobs": [PASSED_JOB]})
    responses.get(f"{API}/issues/7/comments", json=[])
    posted = responses.post(f"{API}/issues/7/comments", json={"id": 1})
    assert run_action(config) == 0
    assert "flipped fail→pass on 1 other run(s) in the last 20 runs" in _body(posted.calls[0])


@responses.activate
def test_successful_first_attempt_is_ignored(config, tmp_path):
    config.event_path = _write_event(tmp_path, conclusion="success")
    assert run_action(config) == 0
    assert len(responses.calls) == 0


@responses.activate
def test_cancelled_run_is_ignored(config, tmp_path):
    config.event_path = _write_event(tmp_path, conclusion="cancelled", attempt=2)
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


def test_local_mode_json(capsys, tmp_path):
    log = tmp_path / "x.txt"
    log.write_text(load_fixture("timeout.txt"), encoding="utf-8")
    assert failfix_main.main(["--log-file", str(log), "--regex-only", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["category"] == "timeout"


@responses.activate
def test_local_run_id_dry_run_compares_existing_attempts(capsys, monkeypatch, tmp_path):
    monkeypatch.setenv("GITHUB_TOKEN", "test-token")
    monkeypatch.setenv("FAILFIX_HISTORY_DB", str(tmp_path / "h.db"))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    responses.get(f"{API}/actions/runs/100", json={"id": 100, "run_attempt": 2, "head_sha": "abc1234567"})
    _mock_attempt(1, [FAILED_JOB])
    _mock_attempt(2, [FAILED_AGAIN])
    _mock_log()
    assert failfix_main.main(["--run-id", "100", "--repo", "student/demo", "--dry-run"]) == 0
    assert "🔴 REAL FAILURE" in capsys.readouterr().out
    assert not any(c.request.method == "POST" for c in responses.calls)   # dry run never posts
    assert load_records(tmp_path / "h.db")[0]["verdict"] == "REAL FAILURE"
