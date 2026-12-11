FROM node:24-bookworm-slim AS legacy-frontend
WORKDIR /web
COPY development/apps/replay-web/package.json development/apps/replay-web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY development/apps/replay-web/ ./
RUN npm run build -- --base /legacy/

FROM node:24-bookworm-slim AS frontend
WORKDIR /web
COPY matchmind_web/package.json matchmind_web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY matchmind_web/ ./
RUN npm run build

FROM python:3.12.2-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/cloud_src:/app/development/apps/replay-api/src:/app/fyp/src \
    PYTHONNOUSERSITE=1 \
    OMP_NUM_THREADS=1 \
    OPENBLAS_NUM_THREADS=1 \
    MKL_NUM_THREADS=1 \
    NUMEXPR_NUM_THREADS=1 \
    NUMBA_NUM_THREADS=1 \
    FYP_ADMIN_LOOPBACK_HTTP=0 \
    FYP_CLOUD_STATE_DIR=/tmp/fyp-cloud \
    FYP_CLOUD_WEB_DIST=/app/development/apps/replay-web/dist \
    FYP_MATCHMIND_WEB_DIST=/app/matchmind/dist
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates libgomp1 \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements-cloud.txt ./
RUN python -m pip install --no-cache-dir -r requirements-cloud.txt
COPY development/ /app/development/
COPY fyp/ /app/fyp/
COPY cloud_src/ /app/cloud_src/
COPY --from=legacy-frontend /web/dist/ /app/development/apps/replay-web/dist/
COPY --from=frontend /web/dist/ /app/matchmind/dist/
RUN python -m compileall -q /usr/local/lib/python3.12 /app/cloud_src /app/development/apps/replay-api/src /app/fyp/src
WORKDIR /app/development
CMD ["python", "/app/cloud_src/start.py"]
