# FailFix(ci-failure-triage bot)

A Python bot that diagnoses failed GitHub Actions runs and flags likely flaky tests in pull request comments.

## Planned features

- Classify CI failures with an LLM and cite the relevant log lines.
- Use pytest rerun history to flag tests that pass and fail on the same commit.
- Fall back to regex classification if the LLM API is unavailable.

## Evaluation

Compare classification accuracy against a regex baseline on 30–50 labeled CI logs and measure time to identify failures with at least five users.

**Stack:** Python, GitHub Actions, GitHub API, pytest, Docker  
**Status:** In development · Advanced Python Capstone, Track B  
**Author:** Munaza Zahoor

