FROM python:3.11-slim

ARG PIP_INDEX_URL=""

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    APP_HOST=0.0.0.0 \
    APP_PORT=8000 \
    CACHE_DB_PATH=/app/data/cache.db \
    APP_DB_PATH=/app/data/app.db \
    CHECKPOINT_DB_PATH=/app/data/checkpoints.db

WORKDIR /app

COPY pyproject.toml ./
COPY src ./src

RUN if [ -n "$PIP_INDEX_URL" ]; then \
        pip install --no-cache-dir -i "$PIP_INDEX_URL" .; \
    else \
        pip install --no-cache-dir .; \
    fi \
    && mkdir -p /app/data

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=3)" || exit 1

CMD ["python", "-m", "trip_agent.main"]
