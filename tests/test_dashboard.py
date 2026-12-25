"""Dashboard tests: the page is rendered in memory, with no browser and no network."""

from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

from dashboard import app as dashboard  # noqa: E402
from failfix.history import save_records  # noqa: E402

APP = str(Path(dashboard.__file__))


def record(run_id, verdict, category="test"):
    return {"repo": "o/r", "run_id": run_id, "attempt": 2, "job_name": "tests", "category": category, "verdict": verdict,
            "classifier": "llm", "head_sha": "abcdef1234", "run_url": "https://example.com",
            "timestamp": f"2026-12-0{run_id}T10:00:00+00:00"}


def render(monkeypatch, db):
    monkeypatch.setenv("FAILFIX_HISTORY_DB", str(db))
    app = AppTest.from_file(APP, default_timeout=60).run()
    assert not app.exception
    return app


def test_history_and_evaluation_are_shown(monkeypatch, tmp_path):
    db = tmp_path / "h.db"
    save_records(db, [record(1, "FLAKY"), record(2, "REAL FAILURE"), record(3, "REAL FAILURE", "syntax")])
    app = render(monkeypatch, db)
    assert [m.value for m in app.metric] == ["3", "2", "1", "3 of 3"]
    table = app.dataframe[0].value
    assert list(table["Category"]) == ["syntax", "test", "test"]        # newest first
    assert table["Commit"][0] == "abcdef1"


def test_empty_history_explains_what_to_do(monkeypatch, tmp_path):
    app = render(monkeypatch, tmp_path / "missing.db")
    assert "failfix.history sync" in app.info[0].value


def test_scores_match_evaluate():
    results = [{"log_id": i, "true_category": t, "failfix": f, "regex": r} for i, t, f, r in
               [("a", "test", "test", "other"), ("b", "syntax", "other", "syntax")]]
    table = dashboard.score_table(results, {"b"})
    assert list(table["Logs"]) == ["Original 1", "Original 1", "Full 2", "Full 2"]
    assert list(table["Accuracy"]) == ["100.0%", "0.0%", "50.0%", "50.0%"]
    per_category = dashboard.category_table(results)
    assert list(per_category["Logs"]) == ["1 of 1", "0 of 1", "0 of 1", "1 of 1"]
