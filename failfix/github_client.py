"""GitHub REST API client: runs, jobs, logs, re-runs, pull requests and comments."""

import time

import requests

FAILED_CONCLUSIONS = ("failure", "timed_out")


def comment_marker(run_id: int) -> str:
    """Hidden HTML marker that identifies the comment for a run."""
    return f"<!-- failfix:run-{run_id} -->"


class GitHubError(RuntimeError):
    """Raised when a GitHub API call fails."""


class GitHubClient:
    def __init__(self, token: str, repository: str, api_url: str = "https://api.github.com"):
        if not token:
            raise GitHubError("GITHUB_TOKEN is not set")
        if not repository or "/" not in repository:
            raise GitHubError(f"repository must look like 'owner/repo', got {repository!r}")
        self.repo = repository
        self.api_url = api_url.rstrip("/")
        self.session = requests.Session()
        self.session.headers.update({
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "failfix-bot",
        })

    # ---- requests --------------------------------------------------------------
    def _url(self, path: str) -> str:
        return f"{self.api_url}/repos/{self.repo}{path}"

    def _request(self, method: str, path: str, **kwargs) -> requests.Response:
        response = self.session.request(method, self._url(path), timeout=30, **kwargs)
        if response.status_code >= 400:
            raise GitHubError(f"{method} {path} failed: HTTP {response.status_code} {response.text[:200]}")
        return response

    def _get_all(self, path: str, key: str | None = None) -> list:
        """GET every page of a list endpoint."""
        items: list = []
        url = self._url(path)
        params = {"per_page": 100}
        while url:
            response = self.session.get(url, params=params, timeout=30)
            if response.status_code >= 400:
                raise GitHubError(f"GET {path} failed: HTTP {response.status_code}")
            data = response.json()
            items.extend(data[key] if key else data)
            url = response.links.get("next", {}).get("url")
            params = None  # the next URL already has the query string
        return items

    # ---- runs, jobs and logs -----------------------------------------------
    def get_run(self, run_id: int) -> dict:
        return self._request("GET", f"/actions/runs/{run_id}").json()

    def list_failed_runs(self, limit: int = 30) -> list[dict]:
        """Most recent failed workflow runs (used by eval/collect_logs.py)."""
        params = {"status": "failure", "per_page": max(1, min(100, limit))}
        return self._request("GET", "/actions/runs", params=params).json().get("workflow_runs", [])

    def get_failed_jobs(self, run_id: int) -> list[dict]:
        """Failed jobs of the latest attempt."""
        jobs = self._get_all(f"/actions/runs/{run_id}/jobs?filter=latest", key="jobs")
        return [job for job in jobs if job.get("conclusion") in FAILED_CONCLUSIONS]

    def get_attempt(self, run_id: int, attempt: int) -> dict:
        """One attempt of a run (status, conclusion, head_sha)."""
        return self._request("GET", f"/actions/runs/{run_id}/attempts/{attempt}").json()

    def get_attempt_jobs(self, run_id: int, attempt: int) -> list[dict]:
        """All jobs of one attempt."""
        return self._get_all(f"/actions/runs/{run_id}/attempts/{attempt}/jobs", key="jobs")

    def rerun_failed_jobs(self, run_id: int) -> None:
        """Re-run the failed jobs as the next attempt of the same run (needs actions: write)."""
        self._request("POST", f"/actions/runs/{run_id}/rerun-failed-jobs")

    def wait_for_attempt(self, run_id: int, attempt: int, timeout_s: float, poll_s: float = 20,
                         sleep=time.sleep, clock=time.monotonic) -> dict | None:
        """Poll until the attempt completes; return it, or None after `timeout_s`."""
        deadline = clock() + timeout_s
        while True:
            try:
                run = self.get_attempt(run_id, attempt)
                if run.get("status") == "completed":
                    return run
            except GitHubError:
                pass  # the attempt can take a few seconds to appear
            if clock() + poll_s > deadline:
                return None
            sleep(poll_s)

    def list_recent_runs(self, workflow_id: int, limit: int = 20) -> list[dict]:
        """Latest runs of one workflow, newest first."""
        params = {"per_page": max(1, min(100, limit))}
        return self._request("GET", f"/actions/workflows/{workflow_id}/runs", params=params).json().get(
            "workflow_runs", [])

    def get_job_log(self, job_id: int) -> str:
        """Download one job log. Logs are UTF-8 with a BOM but are served without a charset."""
        content = self._request("GET", f"/actions/jobs/{job_id}/logs").content
        return content.decode("utf-8-sig", errors="replace")

    # ---- pull requests and comments ----------------------------------------
    def find_pr_for_commit(self, sha: str) -> int | None:
        """Number of a PR containing this commit, preferring open ones."""
        pulls = self._request("GET", f"/commits/{sha}/pulls").json()
        open_pulls = [p for p in pulls if p.get("state") == "open"]
        chosen = (open_pulls or pulls or [None])[0]
        return chosen["number"] if chosen else None

    def find_comment(self, pr_number: int, marker: str) -> dict | None:
        """The comment on this PR that contains the marker, if any."""
        for comment in self._get_all(f"/issues/{pr_number}/comments"):
            if marker in (comment.get("body") or ""):
                return comment
        return None

    def list_issue_comments(self) -> list[dict]:
        """All issue and PR comments of the repository."""
        return self._get_all("/issues/comments")

    def upsert_comment(self, pr_number: int, body: str, marker: str) -> dict:
        """Edit the existing comment for this marker, or create one."""
        existing = self.find_comment(pr_number, marker)
        if existing:
            return self._request("PATCH", f"/issues/comments/{existing['id']}", json={"body": body}).json()
        return self._request("POST", f"/issues/{pr_number}/comments", json={"body": body}).json()
