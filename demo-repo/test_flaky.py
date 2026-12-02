"""INTENTIONALLY FLAKY TEST - this is on purpose, do not "fix" it.

It fails about 50% of the time, with no code change, to imitate a real flaky
test (e.g. one that depends on timing or a network call). FailFix should call
it FLAKY when it fails on one attempt and passes on the re-run of the same commit.

In CI it runs in its own job, only when the repository variable RUN_FLAKY=true.
"""

import random


def test_sometimes_fails():
    roll = random.random()
    print(f"random roll = {roll:.3f} (test fails if below 0.5)")
    assert roll >= 0.5, f"flaky failure: random roll {roll:.3f} was below 0.5"
