FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY failfix/ ./failfix/

# GitHub sets the working directory to /github/workspace; PYTHONPATH locates the package.
ENTRYPOINT ["python", "-m", "failfix.main"]
