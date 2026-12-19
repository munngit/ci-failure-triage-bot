"""GitHub API tests. `responses` intercepts every HTTP call, so nothing reaches GitHub."""

import pytest
import responses

from failfix.github_client import GitHubClient, GitHubError

API = "https://api.github.com/repos/student/demo"


@pytest.fixture
def gh():
    return GitHubClient("test-token", "student/demo")


def test_needs_token_and_repo():
    with pytest.raises(GitHubError):
        GitHubClient("", "student/demo")
    with pytest.raises(GitHubError):
        GitHubClient("t", "not-a-repo")


@responses.activate
def test_sends_token_header(gh):
    responses.get(f"{API}/actions/runs/5", json={"id": 5})
    gh.get_run(5)
    assert responses.calls[0].request.headers["Authorization"] == "Bearer test-token"


@responses.activate
def test_get_failed_jobs_filters_and_paginates(gh):
    page2 = f"{API}/actions/runs/5/jobs?page=2"
    responses.get(f"{API}/actions/runs/5/jobs",
                  json={"jobs": [{"id": 1, "conclusion": "success"}, {"id": 2, "conclusion": "failure"}]},
                  headers={"Link": f'<{page2}>; rel="next"'})
    responses.get(page2, json={"jobs": [{"id": 3, "conclusion": "timed_out"}]})
    jobs = gh.get_failed_jobs(5)
    assert [j["id"] for j in jobs] == [2, 3]


@responses.activate
def test_get_job_log_follows_redirect(gh):
    responses.get(f"{API}/actions/jobs/9/logs", status=302,
                  headers={"Location": "https://logs.example.com/9.txt"})
    responses.get("https://logs.example.com/9.txt", body="the log text")
    assert gh.get_job_log(9) == "the log text"


@responses.activate
def test_get_job_log_is_read_as_utf8(gh):
    # GitHub sends "text/plain" without a charset, and the log starts with a BOM.
    body = b"\xef\xbb\xbf" + "\u2717 caf\u00e9 \U0001f534 ".encode("utf-8") + b"bad byte: \xff"
    responses.get(f"{API}/actions/jobs/9/logs", body=body, content_type="text/plain")
    assert gh.get_job_log(9) == "\u2717 caf\u00e9 \U0001f534 bad byte: \ufffd"


@responses.activate
def test_http_error_raises(gh):
    responses.get(f"{API}/actions/runs/5", status=404, json={"message": "Not Found"})
    with pytest.raises(GitHubError, match="404"):
        gh.get_run(5)


@responses.activate
def test_find_pr_prefers_open_pr(gh):
    responses.get(f"{API}/commits/abc/pulls",
                  json=[{"number": 1, "state": "closed"}, {"number": 7, "state": "open"}])
    assert gh.find_pr_for_commit("abc") == 7


@responses.activate
def test_find_pr_none(gh):
    responses.get(f"{API}/commits/abc/pulls", json=[])
    assert gh.find_pr_for_commit("abc") is None


@responses.activate
def test_upsert_creates_comment_when_none_exists(gh):
    responses.get(f"{API}/issues/7/comments", json=[{"id": 1, "body": "someone else"}])
    responses.post(f"{API}/issues/7/comments", json={"id": 99})
    assert gh.upsert_comment(7, "<!-- m --> hi", "<!-- m -->")["id"] == 99


@responses.activate
def test_upsert_edits_existing_comment(gh):
    responses.get(f"{API}/issues/7/comments", json=[{"id": 55, "body": "<!-- m --> old"}])
    responses.patch(f"{API}/issues/comments/55", json={"id": 55})
    assert gh.upsert_comment(7, "<!-- m --> new", "<!-- m -->")["id"] == 55
    assert responses.calls[-1].request.method == "PATCH"


# ---- Phase 2: re-runs and attempts ------------------------------------------
@responses.activate
def test_rerun_failed_jobs_posts_to_the_right_endpoint(gh):
    call = responses.post(f"{API}/actions/runs/5/rerun-failed-jobs", status=201)
    gh.rerun_failed_jobs(5)
    assert len(call.calls) == 1


@responses.activate
def test_get_attempt_jobs_returns_all_jobs(gh):
    responses.get(f"{API}/actions/runs/5/attempts/2/jobs",
                  json={"jobs": [{"id": 1, "conclusion": "success"}, {"id": 2, "conclusion": "failure"}]})
    assert [j["id"] for j in gh.get_attempt_jobs(5, 2)] == [1, 2]


class FakeClock:
    """Lets the waiting loop run instantly: sleep() just moves the clock forward."""

    def __init__(self):
        self.now = 0.0
        self.sleeps = 0

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps += 1
        self.now += seconds


@responses.activate
def test_wait_for_attempt_polls_until_completed(gh):
    responses.get(f"{API}/actions/runs/5/attempts/2", status=404)                 # not created yet
    responses.get(f"{API}/actions/runs/5/attempts/2", json={"status": "in_progress"})
    responses.get(f"{API}/actions/runs/5/attempts/2", json={"status": "completed", "conclusion": "success"})
    fake = FakeClock()
    run = gh.wait_for_attempt(5, 2, timeout_s=600, poll_s=20, sleep=fake.sleep, clock=fake.clock)
    assert run["conclusion"] == "success"
    assert fake.sleeps == 2


@responses.activate
def test_wait_for_attempt_gives_up_after_timeout(gh):
    responses.get(f"{API}/actions/runs/5/attempts/2", json={"status": "in_progress"})
    fake = FakeClock()
    assert gh.wait_for_attempt(5, 2, timeout_s=60, poll_s=20, sleep=fake.sleep, clock=fake.clock) is None
    assert fake.now <= 60


@responses.activate
def test_list_recent_runs(gh):
    responses.get(f"{API}/actions/workflows/9/runs", json={"workflow_runs": [{"id": 1}, {"id": 2}]})
    assert [r["id"] for r in gh.list_recent_runs(9, 20)] == [1, 2]
