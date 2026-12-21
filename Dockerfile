FROM node:22-alpine AS frontend-builder

WORKDIR /frontend

ARG NPM_REGISTRY="https://registry.npmmirror.com"
ARG VITE_API_BASE_URL=""
ARG VITE_AMAP_JS_KEY=""
ARG VITE_AMAP_SECURITY_JS_CODE=""

ENV VITE_API_BASE_URL=${VITE_API_BASE_URL} \
    VITE_AMAP_JS_KEY=${VITE_AMAP_JS_KEY} \
    VITE_AMAP_SECURITY_JS_CODE=${VITE_AMAP_SECURITY_JS_CODE}

COPY frontend/package.json frontend/package-lock.json ./

RUN if [ -n "$NPM_REGISTRY" ]; then \
        (npm config set registry "$NPM_REGISTRY" && npm ci) \
        || (npm config set registry https://registry.npmjs.org && npm ci); \
    else \
        npm ci; \
    fi

COPY frontend/ ./

RUN npm run build

FROM python:3.11-slim

ARG PIP_INDEX_URL="https://mirrors.aliyun.com/pypi/simple"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    APP_HOST=0.0.0.0 \
    PORT=7860 \
    FRONTEND_DIST_DIR=/app/static \
    CACHE_DB_PATH=/app/data/cache.db \
    APP_DB_PATH=/app/data/app.db \
    CHECKPOINT_DB_PATH=/app/data/checkpoints.db \
    AMAP_MAX_CONCURRENCY=3

WORKDIR /app

COPY backend/pyproject.toml ./
COPY backend/src ./src

RUN if [ -n "$PIP_INDEX_URL" ]; then \
        pip install --no-cache-dir -i "$PIP_INDEX_URL" --extra-index-url https://pypi.org/simple . \
        || pip install --no-cache-dir --index-url https://pypi.org/simple .; \
    else \
        pip install --no-cache-dir .; \
    fi \
    && addgroup --system appgroup \
    && adduser --system --ingroup appgroup --no-create-home appuser \
    && mkdir -p /app/data /app/static \
    && chown -R appuser:appgroup /app

COPY --from=frontend-builder --chown=appuser:appgroup /frontend/dist /app/static

USER appuser

EXPOSE 7860

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import os, urllib.request; port = os.getenv('APP_PORT') or os.getenv('PORT') or '7860'; urllib.request.urlopen(f'http://127.0.0.1:{port}/api/v1/health', timeout=3)" || exit 1

CMD ["python", "-m", "trip_agent.main"]
