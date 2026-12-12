FROM python:3.13-slim AS base

WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y \
    wget \
    gnupg \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies using hash-pinned lockfiles (see ADR-0002)
COPY requirements.lock requirements-security.lock ./
COPY scripts/patch_scrapling_metadata.py /tmp/patch_scrapling_metadata.py
RUN pip install --no-cache-dir --no-deps --require-hashes -r requirements.lock \
 && pip install --no-cache-dir --no-deps --require-hashes -r requirements-security.lock \
 && pip uninstall -y orjson \
 && python /tmp/patch_scrapling_metadata.py \
 && rm /tmp/patch_scrapling_metadata.py

# Install Playwright browsers (global location)
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN mkdir /ms-playwright && playwright install --with-deps chromium

# Create non-root user
RUN useradd -m appuser && chown -R appuser:appuser /ms-playwright /app
USER appuser

# Keep application assets and operational entry points explicit.
COPY --chown=appuser:appuser config.toml alembic.ini ./
COPY --chown=appuser:appuser config ./config
COPY --chown=appuser:appuser alembic ./alembic
COPY --chown=appuser:appuser news_collector ./news_collector
COPY --chown=appuser:appuser noticiencias ./noticiencias
COPY --chown=appuser:appuser scripts/run_collector.py scripts/healthcheck.py scripts/migrate.py ./scripts/

# Environment Defaults
ENV RUN_ENVIRONMENT=production
ENV ENABLE_HEADLESS=true
ENV COLLECTION_INTERVAL_SECONDS=600

# Entrypoint — preferred CLI entrypoint (see README.md "Preferred Entry Points")
CMD ["python", "scripts/run_collector.py"]

# Optional legacy Refinery UI: install its pinned dependencies without
# changing the default collector image or its dependency set.
FROM base AS refinery
USER root
COPY requirements-refinery.lock ./
COPY scripts/patch_scrapling_metadata.py /tmp/patch_scrapling_metadata.py
RUN pip install --no-cache-dir --no-deps --require-hashes -r requirements-refinery.lock \
 && pip uninstall -y orjson \
 && python /tmp/patch_scrapling_metadata.py \
 && rm /tmp/patch_scrapling_metadata.py
USER appuser

# Preserve the historical default build target (the collector image above).
FROM base
