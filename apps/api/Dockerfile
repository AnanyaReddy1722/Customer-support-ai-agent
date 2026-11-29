# Build context: repo root (needs ../../data for policies + seed data).
FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TIKTOKEN_CACHE_DIR=/srv/.tiktoken \
    DATA_DIR=/srv/data

COPY --from=ghcr.io/astral-sh/uv:0.5 /uv /usr/local/bin/uv

WORKDIR /srv/app

# Dependencies first for layer caching.
COPY apps/api/pyproject.toml ./
RUN uv pip install --system -r pyproject.toml

# Pre-fetch the tokenizer so containers never need network for it at runtime.
RUN python -c "import tiktoken; tiktoken.get_encoding('cl100k_base')"

COPY apps/api/app ./app
COPY data /srv/data

RUN useradd --create-home --uid 10001 appuser && chown -R appuser /srv
USER appuser

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
