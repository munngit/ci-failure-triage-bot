# Flaky check: running the flaky test 10+ times

This checks that FailFix applies the flaky rule correctly on a test that is
**known** to be flaky (`test_flaky.py` fails about 50% of the time).

> **A test is FLAKY if, on the same commit SHA, the same job failed on one run attempt and then passed when re-run, with no code change in between.**

You record every trial in `eval/flaky_trials.csv` in the **FailFix** repository
(not in this demo repo). `eval/evaluate.py` reads that file.

## One-time setup

1. The `failfix.yml` and `ci.yml` workflows must be on the demo repo's **`main`**
   branch (GitHub only runs `workflow_run` workflows from the default branch).
2. **Settings → Secrets and variables → Actions → Secrets:** add `GROQ_API_KEY`
   (create one at <https://console.groq.com/keys>).
3. **Settings → Secrets and variables → Actions → Variables:** add `RUN_FLAKY` = `true`.
   (This turns on the `flaky-test` job in `ci.yml`.)
4. **Settings → Actions → General → Workflow permissions:** choose
   *Read and write permissions* (FailFix needs `actions: write` to re-run jobs).
5. Create the trial branch and pull request once:

   ```bash
   git checkout -b flaky-trials main
   git commit --allow-empty -m "Flaky trial 1"
   git push -u origin flaky-trials
   ```

   Open a pull request from `flaky-trials` into `main`. Leave it open for all trials.

## Each trial (repeat 10+ times)

Every trial is a new, empty commit, so each one is a fresh run on a new SHA:

```bash
git commit --allow-empty -m "Flaky trial N"
git push
```

Then:

1. Open the **Actions** tab and wait for the **CI** run of this commit to finish.
   - **CI passed** (the flaky test happened to pass): FailFix does nothing. Record the
     trial with `attempt1_result = pass` and `failfix_verdict = none`. It still counts as a trial.
   - **CI failed:** FailFix starts automatically. It re-runs the failed job once
     (you will see **Attempt #2** of the same CI run) and waits for it.
2. When attempt 2 has finished, look at the FailFix comment on the pull request. It is
   **one** comment that changes from ⏳ PENDING to the final verdict. Do not count a second comment, because there should not be one.
3. Fill in one row of `eval/flaky_trials.csv`:

| Column | What to write |
|---|---|
| `trial` | 1, 2, 3, ... |
| `date` | e.g. `2026-12-10` |
| `pr_url` | link to the pull request |
| `run_url` | link to the CI run (Actions → the run) |
| `head_sha` | first 7 characters of the commit |
| `attempt1_result` | `pass` or `fail` (the `flaky-test` job on attempt 1) |
| `attempt2_result` | `pass`, `fail` or `none` (no re-run happened) |
| `failfix_verdict` | what the comment says: `FLAKY`, `REAL FAILURE`, `PENDING`, `NOT CHECKED` or `none` |
| `expected_verdict` | from the rule, using the two results **you saw**: fail→pass = `FLAKY`, fail→fail = `REAL FAILURE`, pass = `none` |
| `correct` | `yes` if `failfix_verdict` = `expected_verdict`, else `no` |
| `notes` | anything odd (e.g. the comment stayed PENDING, the run was cancelled) |

**Important:** `expected_verdict` comes from what GitHub shows for the two attempts,
**not** from what FailFix says. That way the check is independent of FailFix.

## What to expect

- When the flaky test **fails, then passes on the re-run**, the verdict must be **🟡 FLAKY**,
  every time.
- When it **fails twice in a row** (this happens about half the time a 50% test fails),
  the rule says **🔴 REAL FAILURE**. That is correct under the rule. It also shows the
  rule's known limit: one re-run cannot always catch a flaky test. Write this in the
  report's Limitations. The comment's history line ("flipped fail→pass on N other runs")
  gives a hint in these cases.

## Real-failure and dependency-failure checks

Do each of these at least once, and record them in the same CSV with a note:

| Branch | How | Expected |
|---|---|---|
| `broken-assert` | see README: copy `scenarios/broken-assert/calculator.py` | category `test`, verdict **🔴 REAL FAILURE** (the bug is in the code, so the re-run fails the same way) |
| `broken-dependency` | copy `scenarios/broken-dependency/requirements.txt` | category `dependency`, verdict **🔴 REAL FAILURE** |

Tip: set `RUN_FLAKY` to `false` while doing these two, so the flaky job cannot mix into the result.

## Taking screenshots for the report

Take screenshots of: a PENDING comment, the same comment after it changed to FLAKY, a REAL
FAILURE comment, and the Actions page showing *Attempt #1* and *Attempt #2*.
