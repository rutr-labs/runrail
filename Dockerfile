FROM node:22-alpine AS ui
WORKDIR /build
COPY frontend/package*.json ./
RUN npm ci
COPY frontend ./
RUN npm run build

FROM python:3.11-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
COPY --from=ui /src/runrail/web/static ./src/runrail/web/static
RUN pip install --no-cache-dir ".[apprise]"
# RunRail runs as an ordinary user, not root: a task is whatever command you
# give it, and it should not own the container. A fixed id, so the data
# volume's ownership means the same thing on every host.
RUN groupadd --system --gid 10001 runrail \
    && useradd --system --uid 10001 --gid runrail --home-dir /data --shell /usr/sbin/nologin runrail \
    && mkdir -p /data && chown runrail:runrail /data
# Tasks and services start with a clean environment: what a program needs to
# run, plus your variables and secrets, and not whatever the container was
# started with. RUNRAIL_TASK_ENV_PASS_THROUGH names anything else they need.
ENV RUNRAIL_HOME=/data RUNRAIL_HOST=0.0.0.0 RUNRAIL_CLEAN_TASK_ENV=true RUNRAIL_CONTAINER=true
VOLUME /data
EXPOSE 8080
USER runrail
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/health', timeout=4)"]
CMD ["runrail", "serve", "--host", "0.0.0.0", "--port", "8080"]

