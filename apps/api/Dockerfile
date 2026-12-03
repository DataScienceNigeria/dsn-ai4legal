FROM python:3.12.15-slim AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /srv

# libpq is needed by psycopg, curl by the healthcheck.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libpq5 curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.lock ./
RUN pip install --no-cache-dir --require-hashes -r requirements.lock

COPY . .
RUN pip install --no-cache-dir --no-deps -e .

# The application runs unprivileged. It reaches the database as dsnlai_app,
# which row-level security applies to, so neither layer relies on the other.
RUN useradd --create-home --uid 10001 platform \
    && mkdir -p /var/lib/dsn-lai/storage \
    && chown -R platform:platform /srv /var/lib/dsn-lai
USER platform

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=30s --retries=5 \
    CMD curl -fsS http://127.0.0.1:8000/health || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
