from failfix.log_extractor import clean_line, extract_failure_section, find_error_lines

from .conftest import load_fixture


def test_clean_line_removes_timestamp_and_colours():
    raw = "2026-12-01T10:00:10.2000000Z \x1b[36;1mpip install -r requirements.txt\x1b[0m"
    assert clean_line(raw) == "pip install -r requirements.txt"


def test_clean_line_keeps_normal_text():
    assert clean_line("plain line   ") == "plain line"


def test_section_contains_the_error_and_no_timestamps():
    section = extract_failure_section(load_fixture("dependency.txt"))
    assert "No matching distribution found for totally-made-up-pkg==9.9.9" in section
    assert "2026-12-01T" not in section


def test_long_log_keeps_only_the_area_around_the_error():
    noise = [f"2026-12-01T10:00:00.0000000Z setup line {i}" for i in range(500)]
    log = "\n".join(noise + ["2026-12-01T10:00:00.0000000Z ##[error]boom happened"])
    section = extract_failure_section(log, context_lines=10)
    assert "boom happened" in section
    assert "setup line 0" not in section       # far-away noise removed
    assert "setup line 495" in section         # nearby context kept


def test_gaps_between_windows_are_marked():
    lines = ["ERROR: first problem"] + [f"filler {i}" for i in range(100)] + ["ERROR: second problem"]
    section = extract_failure_section("\n".join(lines), context_lines=5)
    assert "first problem" in section and "second problem" in section
    assert "..." in section


def test_no_error_lines_falls_back_to_end_of_log():
    log = "\n".join(f"line {i}" for i in range(200))
    section = extract_failure_section(log, context_lines=10)
    assert section.splitlines()[-1] == "line 199"
    assert "line 0" not in section


def test_section_is_capped_and_keeps_the_end():
    log = "\n".join(["ERROR: x" * 50] * 400 + ["ERROR: the last line"])
    section = extract_failure_section(log, max_chars=1000)
    assert len(section) < 1100
    assert section.endswith("ERROR: the last line")


def test_empty_log():
    assert extract_failure_section("") == ""


def test_passed_lines_are_not_errors():
    lines = ["test_error_handling PASSED", "0 errors", "ERROR: real one"]
    assert find_error_lines(lines) == [2]
