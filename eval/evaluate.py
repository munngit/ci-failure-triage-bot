"""Compare FailFix (LLM) with the regex baseline on the labelled logs.

Usage (after filling in `true_category` in eval/labels.csv):

    python eval/evaluate.py

What it does:
  1. Reads every labelled row of eval/labels.csv and its log in eval/logs/.
     Rows without a label are skipped, so they never use up the API limit.
  2. Classifies each log twice: with the LLM and with the regex rules.
  3. Scores the flaky trials recorded in eval/flaky_trials.csv.
  4. Writes eval/results.md (scores), eval/results.csv (one row per log) and
     eval/accuracy.png (bar chart). Logs listed in eval/targeted_logs.txt were added
     later on purpose, so results.md also gives the scores without them.

Staying inside Groq's free limits:
  - PAUSES: before each call it waits until the last 60 seconds have room for it.
  - CACHE: each LLM result is saved at once in eval/cache/ (git-ignored, because it
    quotes log lines). Running again only calls the API for logs not done yet.
  - DAILY LIMIT: it stops with a message and writes no results, instead of quietly
    scoring regex answers as if they came from the LLM. Run it again tomorrow.

Exit codes: 0 = finished, 1 = setup problem, 2 = stopped early by a rate limit.
"""

import argparse
import csv
import hashlib
import importlib.util
import json
import os
import sys
import time
from collections import Counter, deque
from pathlib import Path

# Allow "python eval/evaluate.py" from the project root to import the failfix package.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from failfix.classifier_llm import (  # noqa: E402
    DAILY_LIMIT_REASON,
    OUTPUT_SCHEMA,
    RATE_LIMIT_REASON,
    SYSTEM_PROMPT,
    classify_with_llm,
)
from failfix.classifier_regex import Classification, classify_with_regex  # noqa: E402
from failfix.config import CATEGORIES, Config, load_config  # noqa: E402
from failfix.log_extractor import extract_failure_section  # noqa: E402

EVAL_DIR = Path(__file__).resolve().parent

# Groq's published limits for openai/gpt-oss-120b (checked Dec 2026). Yours are at
# https://console.groq.com/settings/limits; change them with --rpm and --tpm.
REQUESTS_PER_MINUTE = 10
TOKENS_PER_MINUTE = 8000

REPLY_TOKENS = 2048          # the longest reply classifier_llm.py allows on Groq
CHARS_PER_TOKEN = 3          # cautious guess: logs use more tokens than plain English
RATE_LIMIT_PAUSES = 2        # full-minute pauses on a per-minute 429 before giving up

CHART_NAME = "accuracy.png"
RESULT_COLUMNS = ["log_id", "true_category", "labeller", "failfix", "regex", "classifier", "fallback_reason"]


class SetupError(Exception):
    """Something the user must fix before the evaluation can run."""


class LimitReached(Exception):
    """The API limit is used up; carry on later."""


# ---- input ---------------------------------------------------------------------

def read_labels(path: Path) -> tuple[list[dict], int]:
    """Return (labelled rows, number of rows without a label)."""
    if not path.exists():
        raise SetupError(f"{path} not found.")
    with path.open(newline="", encoding="utf-8-sig") as f:   # -sig: Excel adds a BOM
        rows = list(csv.DictReader(f))
    labelled = []
    for row in rows:
        label = (row.get("true_category") or "").strip().lower()
        if not label:
            continue
        if label not in CATEGORIES:
            raise SetupError(f"{row.get('log_id')}: unknown true_category '{label}'. Use: {', '.join(CATEGORIES)}.")
        labelled.append({"log_id": row["log_id"].strip(), "true_category": label,
                         "labeller": (row.get("labeller") or "").strip() or "not recorded"})
    return labelled, len(rows) - len(labelled)


FLAKY_RESULTS = {"attempt1_result": ("pass", "fail"), "attempt2_result": ("pass", "fail", "none")}
FLAKY_VERDICTS = ("FLAKY", "REAL FAILURE", "PENDING", "NOT CHECKED", "NONE")


def read_flaky_trials(path: Path) -> list[dict]:
    """Read the hand-recorded trials and work out the expected verdict of each one.

    The expected verdict is calculated from the two attempts with the flaky rule, so
    a typing mistake in the `expected_verdict` or `correct` column cannot change a score.
    """
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8-sig") as f:
        rows = [r for r in csv.DictReader(f) if any((v or "").strip() for v in r.values() if isinstance(v, str))]
    trials = []
    for number, row in enumerate(rows, 1):
        name = f"{path.name}, trial {row.get('trial') or number}"
        first, second = ((row.get(c) or "").strip().lower() or "none" for c in FLAKY_RESULTS)
        for column, value in zip(FLAKY_RESULTS, (first, second)):
            if value not in FLAKY_RESULTS[column]:
                raise SetupError(f"{name}: {column} is '{value}'. Use: {', '.join(FLAKY_RESULTS[column])}.")
        verdict = (row.get("failfix_verdict") or "").strip().upper() or "NONE"
        if verdict not in FLAKY_VERDICTS:
            raise SetupError(f"{name}: failfix_verdict is '{verdict}'. Use: {', '.join(FLAKY_VERDICTS)}.")
        if first == "pass":
            expected = "NONE"                    # nothing failed, so FailFix should stay silent
        elif second == "none":
            expected = None                      # never re-run: the rule cannot be applied
        else:
            expected = "FLAKY" if second == "pass" else "REAL FAILURE"
        typed = (row.get("expected_verdict") or "").strip().upper()
        if expected and typed and typed != expected:
            print(f"Note: {name}: expected_verdict says {typed}, but the attempts mean {expected}. Using {expected}.")
        trials.append({"expected": expected, "verdict": verdict})
    return trials


def read_targeted(path: Path) -> tuple[set[str], str]:
    """Return (ids of the logs added on purpose, the note explaining them from the # lines)."""
    if not path.exists():
        return set(), ""
    lines = [line.strip() for line in path.read_text(encoding="utf-8-sig").splitlines()]
    note = "\n".join(line.lstrip("#").strip() for line in lines if line.startswith("#"))
    return {line for line in lines if line and not line.startswith("#")}, note


# ---- pausing -------------------------------------------------------------------

def estimate_tokens(section: str) -> int:
    """Rough upper estimate of one request: prompt + schema + log + longest reply."""
    chars = len(SYSTEM_PROMPT) + len(json.dumps(OUTPUT_SCHEMA)) + len(section)
    return chars // CHARS_PER_TOKEN + REPLY_TOKENS


class Pacer:
    """Waits so that no 60-second window goes over the request or token limit."""

    def __init__(self, rpm: int, tpm: int, clock=time.monotonic, sleep=time.sleep):
        self.rpm, self.tpm, self.clock, self.sleep = rpm, tpm, clock, sleep
        self.calls: deque = deque()          # (time, tokens) of calls in the last minute

    def wait(self, tokens: int) -> None:
        while True:
            now = self.clock()
            while self.calls and now - self.calls[0][0] >= 60:
                self.calls.popleft()
            used = sum(t for _, t in self.calls)
            # An empty window always lets one call through, even a very large one.
            if not self.calls or (len(self.calls) < self.rpm and used + tokens <= self.tpm):
                self.calls.append((now, tokens))
                return
            pause = 60 - (now - self.calls[0][0])
            print(f"  pausing {pause:.0f}s to stay under the per-minute limit...", flush=True)
            self.sleep(pause)


# ---- cache ---------------------------------------------------------------------

def cache_key(section: str, config: Config) -> str:
    """Changes if the log, model, provider, prompt or schema changes, so old answers are never reused."""
    parts = [config.provider, config.model, SYSTEM_PROMPT, OUTPUT_SCHEMA, section]
    return hashlib.sha256(json.dumps(parts).encode("utf-8")).hexdigest()


class Cache:
    """LLM results saved in one JSON file. Regex fallbacks are never saved, so they are retried."""

    def __init__(self, path: Path):
        self.path = path
        self.data: dict[str, dict] = {}
        if path.exists():
            try:
                self.data = json.loads(path.read_text(encoding="utf-8"))
            except ValueError as exc:
                raise SetupError(f"The cache file {path} is damaged ({exc}). Delete it to start again.") from exc

    def get(self, key: str) -> Classification | None:
        saved = self.data.get(key)
        return Classification(**saved) if saved else None

    def put(self, key: str, result: Classification) -> None:
        self.data[key] = result.to_dict()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Write a second file, then swap it in: stopping halfway cannot damage the cache.
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(self.data, indent=1, ensure_ascii=False), encoding="utf-8")
        os.replace(temp, self.path)


# ---- classifying ---------------------------------------------------------------

def needs_fixing(reason: str) -> bool:
    """Problems that would hit EVERY log, so carrying on would only measure regex."""
    return (reason.startswith(("no ", "unknown FAILFIX_PROVIDER")) or "was rejected" in reason
            or "HTTP 403" in reason or "HTTP 404" in reason)


def ask_llm(section: str, config: Config, pacer: Pacer | None) -> Classification:
    """One LLM classification. Raises instead of returning a rate-limited regex answer."""
    for attempt in range(RATE_LIMIT_PAUSES + 1):
        if pacer:
            pacer.wait(estimate_tokens(section))
        result = classify_with_llm(section, config)
        reason = result.fallback_reason or ""
        if reason == DAILY_LIMIT_REASON:
            raise LimitReached("The DAILY API limit is reached.")
        if reason and needs_fixing(reason):
            raise SetupError(f"The LLM cannot be used: {reason}. Model: {config.model}. Check your .env file.")
        if reason != RATE_LIMIT_REASON:
            return result
        if attempt < RATE_LIMIT_PAUSES:
            print("  rate limit reached; pausing 60s...", flush=True)
            time.sleep(60)
    raise LimitReached("The API is still rate-limited after several pauses (possibly the daily limit).")


def evaluate(rows: list[dict], logs_dir: Path, config: Config, cache: Cache, pacer: Pacer | None) -> list[dict]:
    """Classify every labelled log with both methods."""
    missing = [r["log_id"] for r in rows if not (logs_dir / f"{r['log_id']}.txt").exists()]
    if missing:
        raise SetupError(f"Log files missing from {logs_dir}: {', '.join(missing)}")

    results = []
    for number, row in enumerate(rows, 1):
        raw = (logs_dir / f"{row['log_id']}.txt").read_text(encoding="utf-8", errors="replace")
        section = extract_failure_section(raw, config.context_lines, config.max_log_chars)
        key = cache_key(section, config)
        answer = cache.get(key)
        source = "LLM, cached"
        if answer is None:
            try:
                answer = ask_llm(section, config, pacer)
            except LimitReached as exc:
                raise LimitReached(
                    f"{exc}\n{number - 1} of {len(rows)} logs were processed. LLM results so far are saved in "
                    f"{cache.path}.\nNo results were written. Run the same command again later (tomorrow for the "
                    "daily limit) to continue from here.") from exc
            source = "LLM"
            if answer.method == "llm":
                cache.put(key, answer)
            else:
                source = f"regex fallback: {answer.fallback_reason}"
        regex = classify_with_regex(section)
        results.append({"log_id": row["log_id"], "true_category": row["true_category"],
                        "labeller": row["labeller"], "failfix": answer.category, "regex": regex.category,
                        "classifier": "llm" if answer.method == "llm" else "regex-fallback",
                        "fallback_reason": answer.fallback_reason or ""})
        print(f"[{number}/{len(rows)}] {row['log_id']}: true={row['true_category']} "
              f"failfix={answer.category} regex={regex.category} ({source})", flush=True)
    return results


# ---- scoring -------------------------------------------------------------------

def accuracy(results: list[dict], method: str) -> float:
    return sum(r[method] == r["true_category"] for r in results) / len(results)


def macro_f1(results: list[dict], method: str) -> float:
    """Average F1 over the categories that appear in the hand labels."""
    scores = []
    for category in {r["true_category"] for r in results}:
        tp = sum(r[method] == category == r["true_category"] for r in results)
        wrong = sum((r[method] == category) != (r["true_category"] == category) for r in results)
        scores.append(2 * tp / (2 * tp + wrong))
    return sum(scores) / len(scores)


def usage_lines(results: list[dict]) -> list[str]:
    """How many logs really used the LLM, and why the others did not."""
    llm = sum(r["classifier"] == "llm" for r in results)
    lines = [f"Classified by LLM: {llm} of {len(results)}",
             f"Classified by regex fallback: {len(results) - llm} of {len(results)}"]
    reasons = Counter(r["fallback_reason"] for r in results if r["classifier"] != "llm")
    lines += [f"Fallback reason: {reason} ({count})" for reason, count in reasons.most_common()]
    return lines


def flaky_lines(trials: list[dict]) -> list[str]:
    """The flaky-trial section of results.md."""
    if not trials:
        return ["No flaky trials recorded yet in `flaky_trials.csv`."]
    kinds = [("FLAKY", "Failed, then passed on the re-run"), ("REAL FAILURE", "Failed twice"),
             ("NONE", "Passed first time (no comment expected)")]
    lines = [f"Trials recorded: {len(trials)}", "", "| What happened | Expected verdict | Trials | Correct |", "|---|---|---|---|"]
    for expected, description in kinds:
        verdicts = [t["verdict"] for t in trials if t["expected"] == expected]
        correct = f"{verdicts.count(expected)} of {len(verdicts)}" if verdicts else "–"
        lines.append(f"| {description} | {expected.lower() if expected == 'NONE' else expected} | {len(verdicts)} | {correct} |")
    lines += ["", "Correct means that FailFix's verdict follows the flaky rule for the two attempts. It does not mean that "
              "the test is or is not flaky: a flaky test that fails twice in a row is called REAL FAILURE."]
    unscored = sum(t["expected"] is None for t in trials)
    if unscored:
        lines += ["", f"Not scored: {unscored} (failed, but there was no re-run to compare with)."]
    return lines


def batch_lines(results: list[dict], targeted: set[str], note: str) -> list[str]:
    """Scores for the original batch next to the full set. Empty if there is only one batch."""
    original = [r for r in results if r["log_id"] not in targeted]
    if not original or len(original) == len(results):
        return []
    sets = {f"Original {len(original)}": original, f"Full {len(results)}": results}
    methods = {"FailFix": "failfix", "Regex": "regex"}
    out = ["", "## Original batch and full set", "",
           f"Batches: {len(original)} logs collected generally + {len(results) - len(original)} targeted logs.",
           "", note, "",
           "| Logs | FailFix accuracy | Regex accuracy | FailFix macro-F1 | Regex macro-F1 | By LLM | By regex fallback |",
           "|---|---|---|---|---|---|---|"]
    for name, subset in sets.items():
        llm = sum(r["classifier"] == "llm" for r in subset)
        cells = [f"{accuracy(subset, m):.1%}" for m in methods.values()]
        cells += [f"{macro_f1(subset, m):.3f}" for m in methods.values()]
        out.append(f"| {name} | " + " | ".join(cells) + f" | {llm} | {len(subset) - llm} |")
    out += ["", "Correct per category:", "",
            "| Category | " + " | ".join(f"{name}: {m}" for name in sets for m in methods) + " |",
            "|---" * (1 + len(sets) * len(methods)) + "|"]
    for category in CATEGORIES:
        cells = []
        for subset in sets.values():
            rows = [r for r in subset if r["true_category"] == category]
            cells += [f"{sum(r[m] == category for r in rows)} of {len(rows)}" if rows else "–" for m in methods.values()]
        out.append(f"| {category} | " + " | ".join(cells) + " |")
    return out


def render_results(results: list[dict], config: Config, trials: list[dict],
                   targeted: tuple[set[str], str] = (set(), "")) -> str:
    names = {"failfix": "FailFix (LLM)", "regex": "Regex baseline"}
    out = ["# Evaluation results", "",
           f"Model: `{config.model}` ({config.provider}) · Labelled logs: {len(results)}", "",
           *[f"- Labelled by: {name} ({count} logs)"
             for name, count in Counter(r["labeller"] for r in results).most_common()],
           *[f"- {line}" for line in usage_lines(results)], "",
           "FailFix scores include any regex fallbacks, because that is what a user would see.", "",
           "| Method | Accuracy | Macro-F1 |", "|---|---|---|"]
    for method, name in names.items():
        out.append(f"| {name} | {accuracy(results, method):.1%} | {macro_f1(results, method):.3f} |")

    batches = batch_lines(results, *targeted)
    if batches:
        out += ["", f"These scores and the sections after the batch comparison cover all {len(results)} logs."]
    out += ["", f"![Accuracy of FailFix and the regex baseline]({CHART_NAME})", *batches]

    out += ["", "## Accuracy per category", "", "| Category | Logs | FailFix (LLM) | Regex baseline |", "|---|---|---|---|"]
    for category in CATEGORIES:
        subset = [r for r in results if r["true_category"] == category]
        cells = [f"{accuracy(subset, m):.1%}" if subset else "–" for m in names]
        out.append(f"| {category} | {len(subset)} | {cells[0]} | {cells[1]} |")

    for method, name in names.items():
        out += ["", f"## Confusion matrix: {name}", "", "Rows are the true category; columns are the prediction.", "",
                "| | " + " | ".join(CATEGORIES) + " |", "|---" * (len(CATEGORIES) + 1) + "|"]
        pairs = Counter((r["true_category"], r[method]) for r in results)
        for true in CATEGORIES:
            out.append(f"| **{true}** | " + " | ".join(str(pairs[true, guess]) for guess in CATEGORIES) + " |")
    out += ["", "## Flaky detection (demo repository)", "", *flaky_lines(trials)]
    return "\n".join(out) + "\n"


def draw_chart(results: list[dict], path: Path) -> None:
    """Bar chart of overall accuracy: FailFix vs the regex baseline."""
    from matplotlib.figure import Figure     # imported here: only needed for the chart

    ink, muted = "#191919", "#666666"
    names = ["FailFix (LLM)", "Regex baseline"]
    values = [100 * accuracy(results, method) for method in ("failfix", "regex")]
    figure = Figure(figsize=(7, 2.6), dpi=200, facecolor="white", layout="constrained")
    axes = figure.subplots()
    bars = axes.barh(names, values, height=0.45, color=["#257de0", "#9c9c9c"])
    axes.bar_label(bars, labels=[f"{v:.1f}%" for v in values], padding=5, color=ink, fontsize=11)
    axes.invert_yaxis()                      # FailFix on top
    axes.set_xlim(0, 112)                    # full 0-100 scale, plus room for the number
    axes.set_xticks(range(0, 101, 25), [f"{t}%" for t in range(0, 101, 25)])
    axes.tick_params(length=0, colors=muted)
    axes.tick_params(axis="y", labelsize=11, labelcolor=ink)
    axes.grid(axis="x", color="#e6e6e6", linewidth=0.8)
    axes.set_axisbelow(True)
    axes.spines[:].set_visible(False)
    axes.set_title(f"Logs classified correctly (n = {len(results)})", loc="left", color=ink, fontsize=12)
    figure.savefig(path)


def write_results(results: list[dict], config: Config, out_dir: Path, trials: list[dict],
                  targeted: tuple[set[str], str] = (set(), "")) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.md").write_text(render_results(results, config, trials, targeted), encoding="utf-8")
    with (out_dir / "results.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=RESULT_COLUMNS)
        writer.writeheader()
        writer.writerows(results)
    draw_chart(results, out_dir / CHART_NAME)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Compare FailFix (LLM) with the regex baseline")
    parser.add_argument("--labels", type=Path, default=EVAL_DIR / "labels.csv")
    parser.add_argument("--logs", type=Path, default=EVAL_DIR / "logs")
    parser.add_argument("--flaky", type=Path, default=EVAL_DIR / "flaky_trials.csv", help="recorded flaky trials")
    parser.add_argument("--targeted", type=Path, default=EVAL_DIR / "targeted_logs.txt",
                        help="ids of logs added on purpose, with a note in # lines")
    parser.add_argument("--cache", type=Path, default=EVAL_DIR / "cache" / "llm_results.json")
    parser.add_argument("--out", type=Path, default=EVAL_DIR, help="folder for the results files")
    parser.add_argument("--rpm", type=int, default=REQUESTS_PER_MINUTE, help="Groq requests per minute (default %(default)s)")
    parser.add_argument("--tpm", type=int, default=TOKENS_PER_MINUTE, help="Groq tokens per minute (default %(default)s)")
    args = parser.parse_args(argv)

    config = load_config()
    pacer = Pacer(args.rpm, args.tpm) if config.provider == "groq" else None
    try:
        # Check everything that can go wrong BEFORE using up any API calls.
        if importlib.util.find_spec("matplotlib") is None:
            raise SetupError("matplotlib is not installed. Run: pip install -r requirements-dev.txt")
        trials = read_flaky_trials(args.flaky)
        targeted = read_targeted(args.targeted)
        rows, unlabelled = read_labels(args.labels)
        if unlabelled:
            print(f"Skipping {unlabelled} logs that have no true_category yet.")
        if not rows:
            raise SetupError(f"No labelled logs in {args.labels}. Fill in the true_category column first.")
        results = evaluate(rows, args.logs, config, Cache(args.cache), pacer)
    except SetupError as exc:
        print(f"\nERROR: {exc}")
        return 1
    except LimitReached as exc:
        print(f"\nSTOPPED: {exc}")
        return 2

    write_results(results, config, args.out, trials, targeted)
    print(f"\nAccuracy: FailFix {accuracy(results, 'failfix'):.1%}, regex {accuracy(results, 'regex'):.1%}")
    print("\n".join(usage_lines(results)))
    if any(r["classifier"] != "llm" for r in results):
        print("Fallbacks are not cached: run the same command again to retry them with the LLM.")
    print(f"Flaky trials recorded: {len(trials)}")
    print(f"Saved results.md, results.csv and {CHART_NAME} in {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
