"""A tiny calculator module. It exists only so the demo tests have something to test."""


def add(a, b):
    return a + b


def subtract(a, b):
    return a - b


def multiply(a, b):
    # DEMO BUG (real failure): uses + instead of *. test_multiply will fail every time.
    return a + b


def divide(a, b):
    if b == 0:
        raise ValueError("cannot divide by zero")
    return a / b
