# failfix-flaky-demo

A small demo repository for **FailFix**, the CI failure triage bot
(<https://github.com/munngit/ci-failure-triage-bot>).

It contains:

| File | Purpose |
|---|---|
| `calculator.py` | A tiny module for the tests to check. |
| `test_stable.py` | Tests that always pass on `main`. |
| `test_flaky.py` | An **intentionally flaky** test that fails about 50% of the time (`random.random() < 0.5`). It runs in its own CI job only when the repository variable `RUN_FLAKY` is `true`. |
| `.github/workflows/ci.yml` | Normal CI: installs requirements and runs pytest. |
| `.github/workflows/failfix.yml` | Runs FailFix whenever CI fails, and posts a comment on the pull request. |
| `scenarios/` | Broken versions of files, used to create the demo branches below. |

## Demo branches (broken on purpose)

Each branch replaces one file with its broken copy from `scenarios/`:

| Branch | Copy this file | Expected FailFix category |
|---|---|---|
| `broken-assert` | `scenarios/broken-assert/calculator.py` → `calculator.py` | `test` (a REAL failure: `multiply` uses `+`) |
| `broken-dependency` | `scenarios/broken-dependency/requirements.txt` → `requirements.txt` | `dependency` (the package does not exist) |
| `broken-syntax` | `scenarios/broken-syntax/calculator.py` → `calculator.py` | `syntax` (missing `:`) |

Example (run from the repository root):

```bash
git checkout -b broken-assert main
cp scenarios/broken-assert/calculator.py calculator.py
git commit -am "Demo: real failure (multiply bug)"
git push -u origin broken-assert
# then open a pull request from broken-assert into main on GitHub
```

## The flaky rule (used in Phase 2)

> **A test is FLAKY if, on the same commit SHA, the same job failed on one run attempt and then passed when re-run, with no code change in between.**
