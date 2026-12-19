"""Tests for the result history (failfix/history.py)."""

import responses

from failfix import history
from failfix.github_client import GitHubClient

API = "https://api.github.com/repos/student/demo"


def record(**overrides):
    base = {"repo": "student/demo", "run_id": 1, "attempt": 2, "job_name": "tests", "category": "test",
            "verdict": "FLAKY", "classifier": "llm", "fallback_reason": None, "flips": 0,
            "head_sha": "abc", "run_url": "https://x/run/1", "job_url": None,
            "timestamp": "2026-12-08T10:00:00+00:00"}
    base.update(overrides)
    return base


def test_data_block_round_trip_survives_tricky_text():
    rec = [record(fallback_reason="weird --> text <!-- and émoji 🟡")]
    block = history.encode_data_block(rec)
    assert "-->" not in block[:-3]          # only the real end of the HTML comment
    assert history.decode_data_block("some comment\n" + block) == rec


def test_decode_ignores_missing_or_broken_blocks():
    assert history.decode_data_block("no data here") == []
    assert history.decode_data_block("<!-- failfix:data !!!notbase64 -->") == []
    assert history.decode_data_block("<!-- failfix:data aGVsbG8= -->") == []   # valid base64, not JSON


def test_save_and_load_upserts_instead_of_duplicating(tmp_path):
    db = tmp_path / "sub" / "h.db"
    assert history.load_records(db) == []                       # no file yet: empty, no crash
    history.save_records(db, [record(verdict="PENDING")])
    history.save_records(db, [record(verdict="FLAKY")])         # same run + job: replaced
    history.save_records(db, [record(run_id=2, timestamp="2026-12-09T10:00:00+00:00")])
    rows = history.load_records(db)
    assert len(rows) == 2
    assert rows[0]["run_id"] == 2                               # newest first
    assert rows[1]["verdict"] == "FLAKY"


@responses.activate
def test_sync_reads_failfix_comments_only(tmp_path):
    responses.get(f"{API}/issues/comments", json=[
        {"body": "a human comment"},
        {"body": "<!-- failfix:run-1 -->\nreport\n" + history.encode_data_block([record()])},
    ])
    gh = GitHubClient("test-token", "student/demo")
    assert history.sync_repo(gh, tmp_path / "h.db") == 1
    assert history.load_records(tmp_path / "h.db")[0]["verdict"] == "FLAKY"


def test_show_command_with_empty_db(tmp_path, capsys):
    assert history.main(["show", "--db", str(tmp_path / "none.db")]) == 0
    assert "No results saved yet" in capsys.readouterr().out
