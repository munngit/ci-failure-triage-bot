# FailFix (ci-failure-triage bot)

A Python bot that diagnoses failed GitHub Actions runs and flags likely flaky tests in pull request comments.

**Stack:** Python, GitHub Actions, GitHub API, pytest, Docker  
**Status:** In development · Advanced Python Capstone, Track B  
**Author:** Munaza Zahoor  
**Student:** Munaza Zahoor (Reg. 582117) · Python Capstone, Track B: Product · **Supervisor:** Dr. Saqib Nazir

## Planned features

- Classify CI failures with an LLM and cite the relevant log lines.
- Use pytest rerun history to flag tests that pass and fail on the same commit.
- Fall back to regex classification if the LLM API is unavailable.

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
2. **Real or flaky?** It checks the re-run history of the failing job and gives a verdict (Phase 2).
3. **Fallback:** if the LLM is unavailable (no key, timeout, API error, bad JSON), regex rules still
   classify the failure, and the comment says *"Classified by regex fallback"*.

Example comment:

```text
### 🔧 FailFix report
Failed run #123 · attempt 1 · commit `abc1234`

#### ❌ Job `tests` — step: Run pytest
**What broke:** `test` — test_multiply expected 12 but multiply(3, 4) returned 7.
**Evidence:**
    FAILED test_stable.py::test_multiply - assert 7 == 12
**Suggested fix:** multiply() uses `+` instead of `*` in calculator.py.
**Real or flaky:** ⏳ not checked yet (flaky detection is added in Phase 2)
_Classified by: LLM (claude-opus-5-5) (fallback: regex)_
```

## The flaky rule

This is the exact rule FailFix uses (the same wording is in `failfix/config.py` and in the PR comment):

> **A test is FLAKY if, on the same commit SHA, the same job failed on one run attempt and then passed when re-run, with no code change in between.**

- **FLAKY:** failed on attempt N, passed on attempt N+1, same SHA.
- **REAL FAILURE:** failed on attempt N and failed again on attempt N+1 with the same failing test/step.
- **PENDING:** the re-run has not finished yet; the same comment is edited when it finishes.

*(Implemented in Phase 2.)*

## How it works

```text
CI workflow fails
  └─ failfix.yml starts (trigger: workflow_run completed, conclusion == failure)
       └─ FailFix Docker action
            1. github_client.py   → list the run's failed jobs, download each job log
            2. log_extractor.py   → keep only the error lines + ~30 lines of context
            3. classifier_llm.py  → Claude returns strict JSON; validated
               classifier_regex.py→ used instead if anything goes wrong
            4. comment.py         → build the Markdown comment
            5. github_client.py   → create the PR comment (or edit FailFix's earlier one)
```

FailFix runs as a **separate workflow** (`workflow_run`) and not as a step inside CI. That way it starts
only after the CI run is completely finished and its logs are available, and in Phase 2 it can re-run the
failed jobs.

### Why the LLM output can be trusted

- The API is asked for a fixed JSON schema (`category`, `explanation`, `evidence_lines`, `suggested_fix`).
- FailFix then **validates** it: every key must be present, and the category must be one of the six.
- **Evidence lines must really exist in the log.** Invented quotes are dropped and replaced with real lines.
- Any failure falls back to the regex classifier, so a comment is always posted.

## Project structure

```text
failfix/
  config.py            settings from environment variables, categories, the flaky rule
  github_client.py     GitHub REST API: runs, jobs, logs, PRs, comments
  log_extractor.py     clean the log and cut out the failing section
  classifier_regex.py  regex baseline + fallback
  classifier_llm.py    Claude classifier with validation and fallback
  comment.py           render the Markdown PR comment
  main.py              entry point (GitHub Action mode and local mode)
tests/                 pytest unit tests (GitHub and Claude are mocked)
eval/                  collect_logs.py, labels.csv, repos.txt (evaluation, Phase 3)
demo-repo/             demo repository with a flaky test and broken scenarios
action.yml, Dockerfile the GitHub Action
```

## Setup (local)

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate     macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
pytest
```

Secrets are **never** stored in the code. Set them as environment variables (or in a `.env` file, which is
git-ignored):

| Variable | Needed for | Notes |
|---|---|---|
| `ANTHROPIC_API_KEY` | LLM classification | Without it, the regex fallback is used. |
| `FAILFIX_MODEL` | optional | Claude model id; default `claude-opus-5-5`. |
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
    if: github.event.workflow_run.conclusion == 'failure'
    runs-on: ubuntu-latest
    steps:
      - uses: munngit/ci-failure-triage-bot@main
        with:
          anthropic_api_key: ${{ secrets.ANTHROPIC_API_KEY }}
```

Then add `ANTHROPIC_API_KEY` under **Settings → Secrets and variables → Actions**.

## Demo repository

`demo-repo/` is pushed as a separate public repository (`failfix-flaky-demo`). It has stable tests, an
intentionally flaky test, and broken branches for a real test failure, a dependency failure and a syntax
error. See [demo-repo/README.md](demo-repo/README.md).

## Evaluation (Phase 3)

Compare classification accuracy against a regex baseline on 30–50 labeled CI logs and measure time to identify failures with at least five users.

- 30–50 failed-run logs from public GitHub repositories are downloaded with `eval/collect_logs.py`.
- Each log is labelled **by hand** with one of the six categories in `eval/labels.csv`. A second person
  labels a random 10-log subset, and agreement % and Cohen's kappa are reported.
- `eval/evaluate.py` (Phase 3) compares FailFix (LLM) with the regex baseline: accuracy (headline),
  per-category accuracy, confusion matrices and macro-F1.

Results will be added here only after running the evaluation on the real labelled logs.

## Status

| Phase | What | Status |
|---|---|---|
| 1 | Log extraction, regex + LLM classifiers with fallback, PR comment via the Action, log collection | ✅ built |
| 2 | Flaky detection: automatic re-run, attempt comparison, verdict, comment update | ⏳ next |
| 3 | Labelling guide, evaluation script, results and chart | ⏳ |
| 4 | Packaging, user study materials | ⏳ |
