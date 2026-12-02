"""A tiny calculator module. It exists only so the demo tests have something to test."""


def add(a, b):
    return a + b


def subtract(a, b):
    return a - b


# DEMO BUG (syntax failure): the colon at the end of the next line is missing.
def multiply(a, b)
    return a * b


def divide(a, b):
    if b == 0:
        raise ValueError("cannot divide by zero")
    return a / b
