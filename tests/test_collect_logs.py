"""Tests for eval/collect_logs.py, with GitHub mocked."""

import csv
import importlib.util
from pathlib import Path

import responses

# eval/ is a folder of scripts, not a package, so load the file directly.
_spec = importlib.util.spec_from_file_location(
    "collect_logs", Path(__file__).parent.parent / "eval" / "collect_logs.py")
collect_logs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(collect_logs)

API = "https://api.github.com/repos/someone/project"


def _mock_repo():
    responses.get(f"{API}/actions/runs", json={"workflow_runs": [{"id": 1, "html_url": "https://x/run/1"}]})
    responses.get(f"{API}/actions/runs/1/jobs", json={"jobs": [
        {"id": 11, "name": "build", "conclusion": "failure", "html_url": "https://x/job/11"},
        {"id": 12, "name": "lint", "conclusion": "success"},
    ]})
    responses.get(f"{API}/actions/jobs/11/logs", body="ERROR: something broke")


@responses.activate
def test_downloads_logs_and_leaves_labels_empty(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    _mock_repo()
    out, labels = tmp_path / "logs", tmp_path / "labels.csv"
    assert collect_logs.main(["--repos", "someone/project", "--out", str(out), "--labels", str(labels)]) == 0

    assert (out / "someone__project__11.txt").read_text(encoding="utf-8") == "ERROR: something broke"
    rows = list(csv.DictReader(labels.open(encoding="utf-8")))
    assert len(rows) == 1
    assert rows[0]["log_id"] == "someone__project__11"
    assert rows[0]["run_url"] == "https://x/job/11"
    assert rows[0]["true_category"] == ""        # labels are added by hand, never guessed


@responses.activate
def test_running_twice_does_not_duplicate(tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "t")
    _mock_repo()
    args = ["--repos", "someone/project", "--out", str(tmp_path / "logs"), "--labels", str(tmp_path / "l.csv")]
    collect_logs.main(args)
    collect_logs.main(args)
    rows = list(csv.DictReader((tmp_path / "l.csv").open(encoding="utf-8")))
    assert len(rows) == 1


def test_missing_token_is_reported(monkeypatch):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    assert collect_logs.main(["--repos", "a/b"]) == 1


def test_repos_file_ignores_comments(tmp_path):
    f = tmp_path / "repos.txt"
    f.write_text("# comment\nowner/one\n\nowner/two  # note\n", encoding="utf-8")
    assert collect_logs.read_repos_file(f) == ["owner/one", "owner/two"]
