"""FailFix dashboard: the saved results and the evaluation, in the browser.

    streamlit run dashboard.py        (or double-click run_dashboard.bat on Windows)

It only READS files, and never calls GitHub or the LLM:
  - data/failfix_history.db   filled by: python -m failfix.history sync --repo owner/repo
  - eval/results.csv          written by: python eval/evaluate.py
  - eval/flaky_trials.csv     the recorded flaky trials

The scores use the functions in eval/evaluate.py, so they always match eval/results.md.
"""

import csv
import sys
from collections import Counter
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parent
EVAL_DIR = ROOT / "eval"
sys.path.insert(0, str(EVAL_DIR))

import evaluate as ev  # noqa: E402
from failfix.config import CATEGORIES, load_config  # noqa: E402
from failfix.history import load_records  # noqa: E402

VERDICT_LABELS = {"FLAKY": "🟡 FLAKY", "REAL FAILURE": "🔴 REAL FAILURE", "PENDING": "⏳ PENDING",
                  "NOT CHECKED": "⚪ NOT CHECKED"}
METHODS = {"FailFix (LLM)": "failfix", "Regex baseline": "regex"}
COLORS = ["#257de0", "#9c9c9c"]          # the same colours as eval/accuracy.png


# ---- data (no Streamlit here, so it is easy to test) --------------------------------

def history_table(records: list[dict]) -> pd.DataFrame:
    """One row per failed job, newest first, with the columns people want to see."""
    return pd.DataFrame([{
        "Time (UTC)": (r["timestamp"] or "")[:16].replace("T", " "), "Repository": r["repo"], "Job": r["job_name"],
        "Category": r["category"], "Verdict": VERDICT_LABELS.get(r["verdict"], r["verdict"]),
        "Classified by": r["classifier"], "Commit": (r["head_sha"] or "")[:7], "Run": r["run_url"],
    } for r in records])


def load_results(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def score_table(results: list[dict], targeted: set[str]) -> pd.DataFrame:
    """Accuracy and macro-F1 for the original batch and for the full set."""
    original = [r for r in results if r["log_id"] not in targeted]
    sets = {f"Full {len(results)}": results}
    if original and len(original) < len(results):
        sets = {f"Original {len(original)}": original, **sets}
    return pd.DataFrame([{"Logs": name, "Method": label, "Accuracy": f"{ev.accuracy(rows, m):.1%}",
                          "Macro-F1": f"{ev.macro_f1(rows, m):.3f}"}
                         for name, rows in sets.items() for label, m in METHODS.items()])


def category_table(results: list[dict]) -> pd.DataFrame:
    """Share of logs classified correctly, per true category and method."""
    out = []
    for category in CATEGORIES:
        rows = [r for r in results if r["true_category"] == category]
        for label, method in METHODS.items():
            if rows:
                right = sum(r[method] == category for r in rows)
                out.append({"Category": category, "Method": label, "Correct (%)": 100 * right / len(rows),
                            "Logs": f"{right} of {len(rows)}"})
    return pd.DataFrame(out)


# ---- page -----------------------------------------------------------------------------

def show_history(records: list[dict]) -> None:
    if not records:
        st.info("No saved results yet. Run: `python -m failfix.history sync --repo owner/repo`")
        return
    repos = sorted({r["repo"] for r in records})
    chosen = st.multiselect("Repository", repos, default=repos)
    records = [r for r in records if r["repo"] in chosen]
    verdicts = Counter(r["verdict"] for r in records)
    cells = st.columns(4)
    cells[0].metric("Failed jobs", len(records))
    cells[1].metric("🔴 Real failures", verdicts["REAL FAILURE"])
    cells[2].metric("🟡 Flaky", verdicts["FLAKY"])
    cells[3].metric("Classified by LLM", f"{sum(r['classifier'] == 'llm' for r in records)} of {len(records)}")
    st.dataframe(history_table(records), hide_index=True, width="stretch",
                 column_config={"Run": st.column_config.LinkColumn(display_text="open")})
    st.caption("One row is one failed job. Runs that pass first time are not listed, because FailFix does not comment on them.")


def show_evaluation(results: list[dict], targeted: set[str], trials: list[dict]) -> None:
    if not results:
        st.info("No evaluation results yet. Run: `python eval/evaluate.py`")
        return
    st.subheader("Classification")
    st.dataframe(score_table(results, targeted), hide_index=True, width="stretch")
    table = category_table(results)
    chart = alt.Chart(table).mark_bar(cornerRadiusEnd=3).encode(
        x=alt.X("Correct (%):Q", scale=alt.Scale(domain=[0, 100]), title="Logs classified correctly (%)"),
        y=alt.Y("Category:N", sort=list(CATEGORIES), title=None),
        yOffset=alt.YOffset("Method:N", sort=list(METHODS)),
        color=alt.Color("Method:N", scale=alt.Scale(domain=list(METHODS), range=COLORS),
                        legend=alt.Legend(orient="top", title=None)),
        tooltip=["Category", "Method", "Logs", alt.Tooltip("Correct (%):Q", format=".1f")],
    ).properties(height=340)
    st.altair_chart(chart, width="stretch")
    with st.expander("Show as a table"):
        st.dataframe(table.pivot(index="Category", columns="Method", values="Logs").reindex(
            [c for c in CATEGORIES if c in set(table["Category"])])[list(METHODS)], width="stretch")
    st.caption("The labels were made by an AI assistant and have not been checked by a person.")
    st.subheader("Flaky trials")
    st.markdown("\n".join(ev.flaky_lines(trials)))


def main() -> None:
    st.set_page_config(page_title="FailFix dashboard", page_icon="🔧", layout="wide")
    st.title("🔧 FailFix dashboard")
    history, evaluation = st.tabs(["History", "Evaluation"])
    with history:
        show_history(load_records(ROOT / load_config().history_db))
    with evaluation:
        show_evaluation(load_results(EVAL_DIR / "results.csv"), ev.read_targeted(EVAL_DIR / "targeted_logs.txt")[0],
                        ev.read_flaky_trials(EVAL_DIR / "flaky_trials.csv"))


if __name__ == "__main__":
    main()
