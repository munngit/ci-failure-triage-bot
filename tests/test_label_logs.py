"""Tests for eval/label_logs.py (the blind labelling helper)."""

import csv
import importlib.util
from pathlib import Path

import pytest

from failfix.config import CATEGORIES

SCRIPT = Path(__file__).parent.parent / "eval" / "label_logs.py"
_spec = importlib.util.spec_from_file_location("label_logs", SCRIPT)
label_logs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(label_logs)


@pytest.fixture
def files(tmp_path):
    logs = tmp_path / "logs"
    logs.mkdir()
    for name in "abc":
        (logs / f"{name}.txt").write_text(f"ERROR: problem in {name}", encoding="utf-8")
    labels = tmp_path / "labels.csv"
    labels.write_text("log_id,repo,run_url,true_category,labeller,notes\n"
                      "a,r,https://x/a,,,\nb,r,https://x/b,syntax,Old,keep me\nc,r,https://x/c,,,\n", encoding="utf-8")
    return labels, logs


def answers(*items):
    items = iter(items)
    return lambda prompt: next(items)


def saved(labels):
    with labels.open(encoding="utf-8") as f:
        return {r["log_id"]: r for r in csv.DictReader(f)}


def test_labels_are_saved_and_existing_ones_kept(files, capsys):
    labels, logs = files
    assert label_logs.label_all(labels, logs, "Me", answers("1", "Timeout")) == 2
    rows = saved(labels)
    assert (rows["a"]["true_category"], rows["a"]["labeller"]) == ("dependency", "Me")
    assert rows["c"]["true_category"] == "timeout"
    assert (rows["b"]["true_category"], rows["b"]["labeller"], rows["b"]["notes"]) == ("syntax", "Old", "keep me")
    out = capsys.readouterr().out
    assert "problem in a" in out and "https://x/a" in out
    assert "problem in b" not in out            # already labelled, so not shown


def test_quit_keeps_labels_so_far(files):
    labels, logs = files
    assert label_logs.label_all(labels, logs, "Me", answers("test", "q")) == 1
    assert saved(labels)["a"]["true_category"] == "test"
    assert saved(labels)["c"]["true_category"] == ""


def test_invalid_input_asks_again_and_skip_saves_nothing(files, capsys):
    labels, logs = files
    assert label_logs.label_all(labels, logs, "Me", answers("9", "banana", "s", "other")) == 1
    assert "Please type" in capsys.readouterr().out
    assert saved(labels)["a"]["true_category"] == ""
    assert saved(labels)["c"]["true_category"] == "other"


def test_back_redoes_the_last_label(files):
    labels, logs = files
    assert label_logs.label_all(labels, logs, "Me", answers("b", "1", "b", "2", "3")) == 2
    assert saved(labels)["a"]["true_category"] == "test"
    assert saved(labels)["c"]["true_category"] == "syntax"


def test_missing_log_file_is_left_out(files, capsys):
    labels, logs = files
    (logs / "a.txt").unlink()
    assert label_logs.label_all(labels, logs, "Me", answers("6")) == 1
    assert "1 unlabelled logs have no file" in capsys.readouterr().out
    assert saved(labels)["a"]["true_category"] == ""


def test_it_is_blind():
    """The script must not be able to see predictions: no classifier, cache or results."""
    code = SCRIPT.read_text(encoding="utf-8").split('"""', 2)[2]
    for word in ("classifier_llm", "classifier_regex", "classify", "cache", "results"):
        assert word not in code


def test_every_category_has_a_definition():
    assert tuple(label_logs.DEFINITIONS) == CATEGORIES
