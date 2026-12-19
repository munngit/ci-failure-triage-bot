# Labelling guide

Every log in `eval/logs/` gets **exactly one** category in `eval/labels.csv`.
These rules were written before any log was collected or read.

## Who labelled

| Role | Name | Logs |
|---|---|---|
| Main labeller | Claude Code (an AI assistant, not a person) | all |
| Second labeller | _to be filled in_ | random 10-log subset |

The `labeller` column in `labels.csv` records who gave each label.

## Categories

| Category | Definition | Example |
|---|---|---|
| `dependency` | A package is missing, cannot be installed or downloaded, has a version conflict, or a new version of it changed or removed something the project uses. | `ERROR: No matching distribution found for foo==9.9.9` |
| `test` | The code ran, but a test or check of its behaviour gave a wrong result. | `FAILED test_math.py::test_add - assert 3 == 4` |
| `syntax` | The code could not be parsed or compiled. | `SyntaxError: invalid syntax` |
| `timeout` | A job, step or test went over a time limit, or was cancelled for taking too long. | `exceeded the maximum execution time of 360 minutes` |
| `configuration` | The CI setup is wrong: workflow file, secrets, environment variables, permissions, runner, or a missing command or file. | `awscli: command not found` |
| `other` | None of the above, or the log does not show the cause. | A lint or formatting failure, a network outage, a crash of the runner |

## Rules

1. **Read the full log**, not only the last lines or the section FailFix extracts.
2. **Label the root cause, not the symptom.** If a package failed to install and the tests then
   failed to import it, the label is `dependency`.
3. **If there are several unrelated failures**, label the one that made the job fail. If more than one
   did, label the first.
4. **An exception inside a test** is `test`, unless the log shows it comes from a missing, incompatible or
   changed third-party package (`dependency`) or from the CI setup (`configuration`).
5. **A test stopped by a time limit** is `timeout`, even though a test runner reports it.
6. **Lint, formatting, type-check, coverage and documentation failures** are `other`: the code runs and no test
   gave a wrong result. If the tool reports that the code cannot be parsed, use `syntax`.
7. **Network and service failures** (a server error, a dropped connection) are `other`, unless what failed was
   downloading or installing a package (`dependency`).
8. **A job that failed only because another job failed** (for example an "all checks passed" gate) is `other`.
9. **If the log does not show the cause**, use `other`. Do not guess from the repository or job name.
10. **Do not look at any prediction** (FailFix, regex, results files or PR comments) before all labels are done.

Write a one-line reason in `notes` for each label.
