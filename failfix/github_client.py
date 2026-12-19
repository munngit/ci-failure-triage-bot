"""Talks to the GitHub REST API.

Everything FailFix needs from GitHub lives here:
  - read a workflow run and its failed jobs,
  - download a job's log,
  - find the pull request for a commit,
  - create the PR comment, or edit it if FailFix already commented on this run.
  - (Phase 2) re-run the failed jobs, read the jobs of each run attempt, wait
    for a re-run to finish, list recent runs, and list all issue comments
    (used by the history sync).

The token comes from the GITHUB_TOKEN environment variable / secret.
"""

import time

import requests

# Job conclusions that count as "failed" for FailFix.
FAILED_CONCLUSIONS = ("failure", "timed_out")


def comment_marker(run_id: int) -> str:
    """An invisible HTML marker put inside our comment, so we can find it again later."""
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

    # ---- low-level helpers -------------------------------------------------
    def _url(self, path: str) -> str:
        return f"{self.api_url}/repos/{self.repo}{path}"

    def _request(self, method: str, path: str, **kwargs) -> requests.Response:
        response = self.session.request(method, self._url(path), timeout=30, **kwargs)
        if response.status_code >= 400:
            raise GitHubError(f"{method} {path} failed: HTTP {response.status_code} {response.text[:200]}")
        return response

    def _get_all(self, path: str, key: str | None = None) -> list:
        """GET every page of a list endpoint (GitHub returns at most 100 items per page)."""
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
            params = None  # the "next" URL already contains the query string
        return items

    # ---- runs, jobs and logs -----------------------------------------------
    def get_run(self, run_id: int) -> dict:
        return self._request("GET", f"/actions/runs/{run_id}").json()

    def list_failed_runs(self, limit: int = 30) -> list[dict]:
        """Most recent workflow runs that ended in failure (used by eval/collect_logs.py)."""
        params = {"status": "failure", "per_page": max(1, min(100, limit))}
        return self._request("GET", "/actions/runs", params=params).json().get("workflow_runs", [])

    def get_failed_jobs(self, run_id: int) -> list[dict]:
        """Return the jobs of the latest attempt of this run that failed."""
        jobs = self._get_all(f"/actions/runs/{run_id}/jobs?filter=latest", key="jobs")
        return [job for job in jobs if job.get("conclusion") in FAILED_CONCLUSIONS]

    def get_attempt(self, run_id: int, attempt: int) -> dict:
        """The run as it was on one attempt (status, conclusion, head_sha)."""
        return self._request("GET", f"/actions/runs/{run_id}/attempts/{attempt}").json()

    def get_attempt_jobs(self, run_id: int, attempt: int) -> list[dict]:
        """ALL jobs of one attempt of a run (passed and failed)."""
        return self._get_all(f"/actions/runs/{run_id}/attempts/{attempt}/jobs", key="jobs")

    def rerun_failed_jobs(self, run_id: int) -> None:
        """Ask GitHub to re-run only the failed jobs. This creates the next attempt
        of the SAME run, so the commit SHA cannot change (needs `actions: write`)."""
        self._request("POST", f"/actions/runs/{run_id}/rerun-failed-jobs")

    def wait_for_attempt(self, run_id: int, attempt: int, timeout_s: float, poll_s: float = 20,
                         sleep=time.sleep, clock=time.monotonic) -> dict | None:
        """Check every `poll_s` seconds until the attempt has finished.

        Returns the finished attempt, or None if it did not finish within
        `timeout_s` (then the comment simply stays PENDING). `sleep` and `clock`
        can be replaced in tests so they run instantly.
        """
        deadline = clock() + timeout_s
        while True:
            try:
                run = self.get_attempt(run_id, attempt)
                if run.get("status") == "completed":
                    return run
            except GitHubError:
                pass  # the new attempt may not exist for a few seconds after the re-run request
            if clock() + poll_s > deadline:
                return None
            sleep(poll_s)

    def list_recent_runs(self, workflow_id: int, limit: int = 20) -> list[dict]:
        """The latest runs of one workflow (any result), newest first."""
        params = {"per_page": max(1, min(100, limit))}
        return self._request("GET", f"/actions/workflows/{workflow_id}/runs", params=params).json().get(
            "workflow_runs", [])

    def get_job_log(self, job_id: int) -> str:
        """Download the plain-text log of one job.

        GitHub answers with a redirect to a temporary download URL; `requests`
        follows it automatically (and drops our token for the other host).

        Logs are UTF-8, but GitHub does not say so in the response, and `requests`
        would then guess Latin-1 and garble symbols. "utf-8-sig" also drops the BOM
        at the start; bytes that are not valid UTF-8 become U+FFFD.
        """
        content = self._request("GET", f"/actions/jobs/{job_id}/logs").content
        return content.decode("utf-8-sig", errors="replace")

    # ---- pull requests and comments ----------------------------------------
    def find_pr_for_commit(self, sha: str) -> int | None:
        """Return the number of an open PR containing this commit, if any."""
        pulls = self._request("GET", f"/commits/{sha}/pulls").json()
        open_pulls = [p for p in pulls if p.get("state") == "open"]
        chosen = (open_pulls or pulls or [None])[0]
        return chosen["number"] if chosen else None

    def find_comment(self, pr_number: int, marker: str) -> dict | None:
        """Find FailFix's earlier comment on this PR (the one containing the marker)."""
        for comment in self._get_all(f"/issues/{pr_number}/comments"):
            if marker in (comment.get("body") or ""):
                return comment
        return None

    def list_issue_comments(self) -> list[dict]:
        """Every comment on every issue/PR of the repository (used by the history sync)."""
        return self._get_all("/issues/comments")

    def upsert_comment(self, pr_number: int, body: str, marker: str) -> dict:
        """Edit our existing comment if there is one; otherwise create a new one.

        This is how FailFix keeps to ONE comment per run.
        """
        existing = self.find_comment(pr_number, marker)
        if existing:
            return self._request("PATCH", f"/issues/comments/{existing['id']}", json={"body": body}).json()
        return self._request("POST", f"/issues/{pr_number}/comments", json={"body": body}).json()
