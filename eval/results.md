# Evaluation results

Model: `openai/gpt-oss-120b` (groq) · Labelled logs: 40

- Labelled by: Claude Code (40 logs)
- Classified by LLM: 40 of 40
- Classified by regex fallback: 0 of 40

FailFix scores include any regex fallbacks, because that is what a user would see.

| Method | Accuracy | Macro-F1 |
|---|---|---|
| FailFix (LLM) | 60.0% | 0.641 |
| Regex baseline | 72.5% | 0.561 |

These scores and the sections after the batch comparison cover all 40 logs.

![Accuracy of FailFix and the regex baseline](accuracy.png)

## Original batch and full set

Batches: 30 logs collected generally + 10 targeted logs.

The evaluation set has two batches. The original batch was collected generally: recent failed runs from a
fixed list of public repositories. The targeted logs were added later, specifically to cover syntax and timeout
failures, because the original batch had none.

The targeted logs were chosen and labelled after the original batch's results had been seen, but before
FailFix or the regex baseline had been run on any of them. They were found by searching for error text
such as "SyntaxError" and "timed out", which the regex rules also look for, so they may favour the regex
baseline. The full set is therefore not a random sample of CI failures.

| Logs | FailFix accuracy | Regex accuracy | FailFix macro-F1 | Regex macro-F1 | By LLM | By regex fallback |
|---|---|---|---|---|---|---|
| Original 30 | 56.7% | 70.0% | 0.605 | 0.413 | 30 | 0 |
| Full 40 | 60.0% | 72.5% | 0.641 | 0.561 | 40 | 0 |

Correct per category:

| Category | Original 30: FailFix | Original 30: Regex | Full 40: FailFix | Full 40: Regex |
|---|---|---|---|---|
| dependency | 4 of 4 | 0 of 4 | 4 of 4 | 0 of 4 |
| test | 5 of 7 | 5 of 7 | 5 of 7 | 5 of 7 |
| syntax | – | – | 5 of 5 | 3 of 5 |
| timeout | – | – | 2 of 5 | 5 of 5 |
| configuration | 3 of 3 | 0 of 3 | 3 of 3 | 0 of 3 |
| other | 5 of 16 | 16 of 16 | 5 of 16 | 16 of 16 |

## Accuracy per category

| Category | Logs | FailFix (LLM) | Regex baseline |
|---|---|---|---|
| dependency | 4 | 100.0% | 0.0% |
| test | 7 | 71.4% | 71.4% |
| syntax | 5 | 100.0% | 60.0% |
| timeout | 5 | 40.0% | 100.0% |
| configuration | 3 | 100.0% | 0.0% |
| other | 16 | 31.2% | 100.0% |

## Confusion matrix: FailFix (LLM)

Rows are the true category; columns are the prediction.

| | dependency | test | syntax | timeout | configuration | other |
|---|---|---|---|---|---|---|
| **dependency** | 4 | 0 | 0 | 0 | 0 | 0 |
| **test** | 2 | 5 | 0 | 0 | 0 | 0 |
| **syntax** | 0 | 0 | 5 | 0 | 0 | 0 |
| **timeout** | 0 | 3 | 0 | 2 | 0 | 0 |
| **configuration** | 0 | 0 | 0 | 0 | 3 | 0 |
| **other** | 0 | 1 | 0 | 0 | 10 | 5 |

## Confusion matrix: Regex baseline

Rows are the true category; columns are the prediction.

| | dependency | test | syntax | timeout | configuration | other |
|---|---|---|---|---|---|---|
| **dependency** | 0 | 0 | 0 | 0 | 0 | 4 |
| **test** | 2 | 5 | 0 | 0 | 0 | 0 |
| **syntax** | 0 | 0 | 3 | 0 | 0 | 2 |
| **timeout** | 0 | 0 | 0 | 5 | 0 | 0 |
| **configuration** | 0 | 0 | 0 | 0 | 0 | 3 |
| **other** | 0 | 0 | 0 | 0 | 0 | 16 |

## Flaky detection (demo repository)

Trials recorded: 10

| What happened | Expected verdict | Trials | Correct |
|---|---|---|---|
| Failed, then passed on the re-run | FLAKY | 2 | 2 of 2 |
| Failed twice | REAL FAILURE | 4 | 4 of 4 |
| Passed first time (no comment expected) | none | 4 | 4 of 4 |

Correct means that FailFix's verdict follows the flaky rule for the two attempts. It does not mean that the test is or is not flaky: a flaky test that fails twice in a row is called REAL FAILURE.
