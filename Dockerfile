# FailFix container image, built by GitHub when the Action runs.
FROM python:3.11-slim

# Don't write .pyc files; show print() output immediately in the Actions log.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

WORKDIR /app

# Install dependencies first so Docker can cache this layer.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY failfix/ ./failfix/

# GitHub runs the container with /github/workspace as the working directory,
# so we rely on PYTHONPATH=/app to find the failfix package.
ENTRYPOINT ["python", "-m", "failfix.main"]
