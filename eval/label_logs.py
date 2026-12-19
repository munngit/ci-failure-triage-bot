"""Blind labelling helper: shows one log at a time and saves YOUR category.

Usage:

    python eval/label_logs.py --labeller "Your Name"

For each log without a label it shows the failing part, the run link and the path of
the full log. You type a category; it is saved to eval/labels.csv straight away, so
you can stop at any time and continue later.

BLIND means the labels must not be influenced by FailFix. This script never runs a
classifier, never reads the LLM cache or the results files, and so cannot show a
prediction. Finish labelling BEFORE running eval/evaluate.py.
"""

import argparse
import csv
import os
import sys
from pathlib import Path

# Allow "python eval/label_logs.py" from the project root to import the failfix package.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from failfix.config import CATEGORIES  # noqa: E402
from failfix.log_extractor import extract_failure_section  # noqa: E402

EVAL_DIR = Path(__file__).resolve().parent

DEFINITIONS = {
    "dependency": "a package is missing, cannot be installed, or has a version conflict",
    "test": "the code ran, but a test gave a wrong result",
    "syntax": "the code could not be parsed or compiled",
    "timeout": "a job, step or test took too long or was cancelled for it",
    "configuration": "the CI setup is wrong: workflow, secrets, permissions, missing command or file",
    "other": "none of these, or the log does not show the cause",
}


def read_rows(path: Path) -> tuple[list[str], list[dict]]:
    with path.open(newline="", encoding="utf-8-sig") as f:   # -sig: Excel adds a BOM
        reader = csv.DictReader(f)
        return list(reader.fieldnames or []), list(reader)


def save_rows(path: Path, columns: list[str], rows: list[dict]) -> None:
    """Write a second file, then swap it in, so stopping halfway cannot damage the labels."""
    temp = path.with_suffix(".tmp")
    with temp.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
    os.replace(temp, path)


def parse_choice(text: str) -> str | None:
    """Turn '2', 'test' or 'TEST' into a category; None if it is not one."""
    text = text.strip().lower()
    if text.isdigit() and 1 <= int(text) <= len(CATEGORIES):
        return CATEGORIES[int(text) - 1]
    return text if text in CATEGORIES else None


def show(row: dict, log_path: Path, position: str) -> None:
    raw = log_path.read_text(encoding="utf-8", errors="replace")
    print("\n" + "=" * 80)
    print(f"{position}  {row['log_id']}")
    print("=" * 80)
    print(extract_failure_section(raw) or "(the log is empty)")
    print("-" * 80)
    print(f"Run:      {row.get('run_url')}")
    print(f"Full log: {log_path}")
    for number, category in enumerate(CATEGORIES, 1):
        print(f"  {number} {category:<14} {DEFINITIONS[category]}")


def label_all(labels_path: Path, logs_dir: Path, labeller: str, ask=input) -> int:
    """Go through the unlabelled logs. Returns how many labels were saved."""
    columns, rows = read_rows(labels_path)
    waiting = [r for r in rows if not (r.get("true_category") or "").strip()]
    ready = [r for r in waiting if (logs_dir / f"{r['log_id']}.txt").exists()]
    if len(ready) < len(waiting):
        print(f"{len(waiting) - len(ready)} unlabelled logs have no file in {logs_dir} and are left out.")

    done: list[dict] = []          # rows labelled in this session, for "back"
    index = 0
    while index < len(ready):
        row = ready[index]
        show(row, logs_dir / f"{row['log_id']}.txt", f"[{index + 1}/{len(ready)}]")
        while True:
            try:
                answer = ask("Category (1-6 or name), s = skip, b = back to the last one you labelled, q = quit: ")
            except (EOFError, KeyboardInterrupt):
                answer = "q"
            command = answer.strip().lower()
            category = parse_choice(answer)
            if category:
                row["true_category"], row["labeller"] = category, labeller
                save_rows(labels_path, columns, rows)
                print(f"Saved: {category}")
                done.append(row)
                index += 1
            elif command == "s":
                index += 1
            elif command == "b" and done:
                previous = done.pop()
                previous["true_category"] = previous["labeller"] = ""
                save_rows(labels_path, columns, rows)
                index = ready.index(previous)
            elif command == "q":
                return len(done)
            else:
                print("Nothing to go back to." if command == "b" else "Please type 1-6, a category name, s, b or q.")
                continue
            break
    return len(done)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Label the collected logs by hand, without seeing any prediction")
    parser.add_argument("--labeller", required=True, help="your name, saved with every label")
    parser.add_argument("--labels", type=Path, default=EVAL_DIR / "labels.csv")
    parser.add_argument("--logs", type=Path, default=EVAL_DIR / "logs")
    args = parser.parse_args(argv)

    if not args.labels.exists():
        print(f"{args.labels} not found. Run eval/collect_logs.py first.")
        return 1
    try:
        saved = label_all(args.labels, args.logs, args.labeller)
    except PermissionError:
        print(f"Could not write {args.labels}. Close it in Excel and try again; earlier labels are saved.")
        return 1
    _, rows = read_rows(args.labels)
    left = sum(not (r.get("true_category") or "").strip() for r in rows)
    print(f"\n{saved} labels saved this time. {len(rows) - left} of {len(rows)} logs are labelled.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
