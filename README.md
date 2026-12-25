# FailFix (ci-failure-triage bot)

A Python bot that diagnoses failed GitHub Actions runs and flags likely flaky tests in pull request comments.

**Author:** Munaza Zahoor (Reg. 582117) · **Supervisor:** Dr. Saqib Nazir  
**Course:** Advanced Python Capstone, Track B: Product  
**Stack:** Python, GitHub Actions, GitHub API, pytest, Docker  
**Status:** Built and evaluated (see [Status](#status) and [Limitations](#limitations-and-future-work))

---

## The problem

Every red GitHub Actions build raises two questions: **what broke?** and **is it a real failure or just a
flaky test?** Developers answer them by scrolling through hundreds of log lines and clicking "re-run jobs".
Small teams and student groups have no DevOps person, so this costs time on every failed build. A re-run
that passes can also hide a real intermittent bug.

## What FailFix does

On every **failed** GitHub Actions run, FailFix posts **one pull request comment** that answers:

1. **What broke?** It extracts the failing part of the log and classifies it into exactly one category
   (`dependency`, `test`, `syntax`, `timeout`, `configuration`, `other`). It explains the cause in plain
   English, quotes the exact log lines as evidence, and suggests a fix.
2. **Real or flaky?** It re-runs the failed jobs once on the same commit, compares the two attempts and
   gives a verdict: 🟡 FLAKY, 🔴 REAL FAILURE or ⏳ PENDING (the same comment is edited when the re-run ends).
3. **Fallback:** if the LLM is unavailable (no key, timeout, API error, bad JSON), regex rules still
   classify the failure, and the comment says *"Classified by regex fallback"*.

Example comment:

```text
### 🔧 FailFix report
Failed run #123 · attempt 1 · re-run: attempt 2 · commit `abc1234`

#### ❌ Job `tests` — step: Run pytest
**What broke:** `test` — test_multiply expected 12 but multiply(3, 4) returned 7.
**Evidence:**
    FAILED test_stable.py::test_multiply - assert 7 == 12
**Suggested fix:** multiply() uses `+` instead of `*` in calculator.py.
**Real or flaky:** 🔴 REAL FAILURE — same commit (abc1234) failed on attempt 1 and failed again on re-run (attempt 2) in the same step (`Run pytest`).
_Classified by: LLM (openai/gpt-oss-120b) · fallback if the LLM fails: regex_
```

## The flaky rule

This is the exact rule FailFix uses (the same wording is in `failfix/config.py` and in the PR comment):

> **A test is FLAKY if, on the same commit SHA, the same job failed on one run attempt and then passed when re-run, with no code change in between.**

- **FLAKY:** failed on attempt N, passed on attempt N+1, same SHA.
- **REAL FAILURE:** failed on attempt N and failed again on attempt N+1 with the same failing test/step.
- **PENDING:** the re-run has not finished yet; the same comment is edited when it finishes.

How it works (`failfix/flaky.py`):

1. CI fails on attempt 1 → FailFix classifies the failure and calls
   `POST /actions/runs/{run_id}/rerun-failed-jobs` **once** (never on attempt 2 or later).
2. It posts the comment with ⏳ PENDING, then waits for attempt 2 (up to `FAILFIX_RERUN_TIMEOUT_MIN`, default 20).
3. It compares each failed job with the same job in attempt 2
   (`GET /actions/runs/{run_id}/attempts/{n}/jobs`) and **edits the same comment**.
4. FailFix also runs when a re-run (attempt ≥ 2) finishes, so the verdict is still filled in if step 2 stopped waiting.

Extra information (not used for the verdict): how many times the same job flipped fail→pass on other
commits in the last 20 runs.

**Known limit:** with one re-run, a flaky test that happens to fail twice in a row is reported as
REAL FAILURE. That is what the rule says. The flip history line hints at it.

## How it works

```text
CI workflow fails
  └─ failfix.yml starts (trigger: workflow_run completed, conclusion == failure)
       └─ FailFix Docker action
            1. github_client.py   → list the run's failed jobs, download each job log
            2. log_extractor.py   → keep only the error lines + ~30 lines of context
            3. classifier_llm.py  → the LLM (Groq or Claude) returns strict JSON; validated
               classifier_regex.py→ used instead if anything goes wrong
            4. comment.py         → build the Markdown comment
            5. github_client.py   → re-run failed jobs once, post the comment (PENDING)
            6. flaky.py           → compare attempt 1 with attempt 2 → FLAKY / REAL FAILURE
            7. github_client.py   → edit the SAME comment with the verdict
```

FailFix runs as a **separate workflow** (`workflow_run`) and not as a step inside CI. That way it starts
only after the CI run is completely finished and its logs are available, and it can re-run the failed jobs.

### Why the LLM output can be trusted

- The API is asked for a fixed JSON schema (`category`, `explanation`, `evidence_lines`, `suggested_fix`).
- FailFix then **validates** it: every key must be present, and the category must be one of the six.
- **Evidence lines must really exist in the log.** Invented quotes are dropped and replaced with real lines.
- If Groq's rate limit is hit (HTTP 429), FailFix retries up to twice, waiting at most 20 seconds each time.
- Any failure falls back to the regex classifier, so a comment is always posted.

## Project structure

```text
ci-failure-triage-bot/
├── action.yml               GitHub Action definition (Docker container action)
├── Dockerfile               image the Action runs in
├── failfix/                 the Python package
│   ├── main.py              entry point (Action mode and local mode)
│   ├── config.py            settings, categories and the flaky rule
│   ├── github_client.py     GitHub REST API: runs, jobs, logs, re-runs, comments
│   ├── log_extractor.py     cuts the failing section out of a job log
│   ├── classifier_llm.py    LLM classifier (Groq or Claude) with validation
│   ├── classifier_regex.py  regex fallback and evaluation baseline
│   ├── flaky.py             FLAKY / REAL FAILURE / PENDING verdicts
│   ├── comment.py           Markdown PR comment
│   └── history.py           result history (SQLite, synced from PR comments)
├── dashboard/               Streamlit dashboard (app.py, run_dashboard.bat, .streamlit/)
├── eval/                    log collection, labels, evaluation script and results
├── tests/                   pytest unit tests (GitHub, Groq and Claude are mocked)
├── demo-repo/               copy of the demo repository (flaky test, broken scenarios)
├── pyproject.toml           project metadata and pytest settings
├── requirements.txt         runtime dependencies
└── requirements-dev.txt     development and test dependencies
```

## Setup (local)

```bash
git clone https://github.com/munngit/ci-failure-triage-bot.git
cd ci-failure-triage-bot
python -m venv .venv
# Windows: .venv\Scripts\activate     macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
pytest                                   # 176 unit tests; GitHub, Groq and Claude are faked
```

Secrets are **never** stored in the code. Copy `.env.example` to `.env` (git-ignored) and fill in your values, or
set them as environment variables. The main ones are below; `.env.example` lists them all.

| Variable | Needed for | Notes |
|---|---|---|
| `GROQ_API_KEY` | LLM classification (default) | Create one at <https://console.groq.com/keys>. Without it, the regex fallback is used. |
| `FAILFIX_PROVIDER` | optional | `groq` (default) or `anthropic`. |
| `ANTHROPIC_API_KEY` | only with `FAILFIX_PROVIDER=anthropic` | Classifies with Claude instead of Groq. |
| `FAILFIX_MODEL` | optional | Model id; default `openai/gpt-oss-120b` (Groq) or `claude-opus-5-5` (Anthropic). |
| `GITHUB_TOKEN` | reading runs/logs, posting comments | Set automatically inside GitHub Actions. |

### Try it on a saved log (no GitHub needed)

```bash
python -m failfix.main --log-file tests/fixtures/dependency.txt            # LLM (if key set) or regex fallback
python -m failfix.main --log-file tests/fixtures/test.txt --regex-only      # regex only
python -m failfix.main --log-file tests/fixtures/syntax.txt --json          # raw JSON result
```

### Try it on a real GitHub run without posting

```bash
python -m failfix.main --run-id 1234567890 --repo owner/repo --dry-run
```

## Using FailFix in a repository

Add `.github/workflows/failfix.yml` to the repository's **default branch**:

```yaml
name: FailFix
on:
  workflow_run:
    workflows: ["CI"]          # the name of your CI workflow
    types: [completed]
permissions:
  actions: write
  contents: read
  issues: write
  pull-requests: write
jobs:
  triage:
    if: >-
      github.event.workflow_run.conclusion == 'failure' ||
      github.event.workflow_run.run_attempt > 1
    runs-on: ubuntu-latest
    timeout-minutes: 30
    steps:
      - uses: munngit/ci-failure-triage-bot@main
        with:
          groq_api_key: ${{ secrets.GROQ_API_KEY }}
```

Then add the key as a GitHub Secret:

1. Create a Groq API key at <https://console.groq.com/keys>.
2. In the repository that uses FailFix, open **Settings → Secrets and variables → Actions → Secrets**.
3. Click **New repository secret**, name it `GROQ_API_KEY`, and paste the key as the value.

To use Claude instead, add an `ANTHROPIC_API_KEY` secret and change the `with:` block to:

```yaml
        with:
          provider: anthropic
          anthropic_api_key: ${{ secrets.ANTHROPIC_API_KEY }}
```

## Result history

Every result (repo, run, job, category, verdict, classifier, time) is saved for the dashboard:

- Each PR comment has an invisible data block at the end (`<!-- failfix:data ... -->`).
- `python -m failfix.history sync --repo owner/repo` copies those results into `data/failfix_history.db`
  (SQLite, git-ignored). `python -m failfix.history show` prints them.
- `python -m failfix.main --run-id ...` saves straight into the same file.

### Dashboard

```bash
cd dashboard
streamlit run app.py
```

The dashboard shows the saved results and the evaluation at <http://localhost:8501>, on your own computer only. On
Windows, double-click `dashboard/run_dashboard.bat`: it activates `.venv`, syncs the demo repository's results and
starts the dashboard. Without internet access it shows the results that are already saved.

## Demo repository

The demo runs in its own public repository,
[munngit/failfix-flaky-demo](https://github.com/munngit/failfix-flaky-demo), which was created from the files in
`demo-repo/`. The two are separate git repositories, so a change in one has to be copied to the other by hand.

It has stable tests, an intentionally flaky test (on only when the repository variable `RUN_FLAKY` is `true`), and
these pull requests, which stay open so that FailFix's comments can be read:

| Pull request | What it shows |
|---|---|
| [#1 `broken-assert`](https://github.com/munngit/failfix-flaky-demo/pull/1) | A real test failure |
| [#2 `broken-dependency`](https://github.com/munngit/failfix-flaky-demo/pull/2) | A dependency failure |
| [#3 `flaky-trials`](https://github.com/munngit/failfix-flaky-demo/pull/3) | The flaky test; each empty commit is one trial |

`scenarios/broken-syntax` holds a syntax error for a fourth branch, which has not been pushed. See
[demo-repo/README.md](demo-repo/README.md) for how the branches are made.

## Evaluation

FailFix's classification accuracy is compared with a regex baseline on 40 labelled CI logs.

- The failed-run logs from public GitHub repositories are downloaded with `eval/collect_logs.py`.
- Each log has one of the six categories in `eval/labels.csv`, following `eval/LABELLING.md`. The current labels
  were made by an AI assistant (Claude Code), not a person, before any prediction for that log was seen. To label by hand, use
  `python eval/label_logs.py --labeller "Your Name"`, which never shows a prediction.
- The set has two batches: 30 logs collected generally, plus 10 collected specifically to cover syntax and timeout
  failures. The 10 were chosen after the first 30 results were seen, but before any result for the 10 existed. They
  are listed in `eval/targeted_logs.txt`, and `eval/results.md` gives scores for both the original 30 and the full 40.
- `python eval/evaluate.py` compares FailFix (LLM) with the regex baseline: accuracy (headline),
  per-category accuracy, confusion matrices, macro-F1, a bar chart and the flaky trials from
  `eval/flaky_trials.csv`.

To stay inside Groq's free limits, `evaluate.py` pauses between calls and saves each LLM result in `eval/cache/`
(git-ignored, because it quotes log lines). If the daily limit is reached, it stops without writing results; run the
same command the next day to continue. At the end it reports how many logs used the LLM and how many used the
regex fallback. If your limits differ, use `--rpm` and `--tpm`.

Results so far, in [eval/results.md](eval/results.md):

- **Classification:** FailFix is less accurate overall than the regex baseline, 60.0% against 72.5% on the full 40
  logs. It has the higher macro-F1, 0.641 against 0.561.
- **Flaky detection:** in 10 trials of a test that is flaky on purpose, every verdict followed the flaky rule. The
  test failed first in 6 trials: 2 passed on the re-run (FLAKY) and 4 failed again (REAL FAILURE). One re-run
  therefore does not always catch a flaky test.

### User pilot

Three users each created their own repository from the
[failfix-flaky-demo](https://github.com/munngit/failfix-flaky-demo) template, added their own Groq key, and broke
the build on purpose. This was a small pilot on the demo project, not a study on real projects.

| User | Failure they introduced | FailFix result | Setup time | Usefulness | Would use |
|---|---|---|---|---|---|
| 1 | Removed the `:` after `def add(a, b)` in `calculator.py` | `syntax` (correct): found the missing colon, suggested `def add(a, b):`; REAL FAILURE | ~3 min (~4 min including waiting) | 5/5 | Yes |
| 2 | Changed `multiply` from `*` to `+` in `calculator.py` | `test` (correct): "multiply(3, 4) returned 7 instead of 12"; REAL FAILURE | ~4 min total | 5/5 | Yes |
| 3 | Set Python `"2.1"` in `.github/workflows/ci.yml` | `configuration` (correct): Python 2.1 not available, suggested 3.11; REAL FAILURE | ~5 min including waiting | 5/5 | Yes |

Their comments: "very quick and easy to set up", "very smooth and fast setup", and "the automatic re-run check is
very helpful".

## Limitations and future work

- **Only a small user pilot, and no second human labeller.** Three users tried FailFix on the demo project, with
  self-reported times and ratings and no flaky case. How much time FailFix saves on real projects was not measured, and
  nobody has checked the AI-made labels. Future work: time how long people take to find a failure's cause with and
  without FailFix on real projects, and have people label the logs independently and report their agreement.
- **The regex baseline is more accurate overall on these logs.** FailFix often calls a failure `configuration` when
  the label is `other`.
- **The dataset is small and not a random sample.** Most categories have 3 to 7 logs, and 10 logs were added on purpose.
- **One re-run cannot catch every flaky test.** A flaky test that fails twice in a row is called REAL FAILURE.

## Status

| Part | Status |
|---|---|
| Log extraction, regex and LLM classifiers with fallback, PR comment via the Action | ✅ built |
| Flaky detection: automatic re-run, attempt comparison, verdict, comment update, result history | ✅ built |
| Labelling guide, evaluation script, results and chart | ✅ done (limits above) |
| Docker Action, demo repository and dashboard | ✅ built |
| User pilot (3 users on the demo project) | ✅ done (limits above) |
