FROM --platform=$BUILDPLATFORM node:26-alpine AS frontend
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.15-alpine AS backend
RUN pip install --no-cache-dir uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --locked --no-dev --no-install-project
COPY backend/ backend/
RUN uv sync --locked --no-dev --no-editable

FROM python:3.15-alpine
# Fixes newer than the base image, and nothing here installs packages at run time.
RUN apk upgrade --no-cache && pip uninstall -y --root-user-action=ignore pip
# yt-dlp merges and checks videos with ffmpeg, and runs YouTube's scripts in Deno's sandbox.
RUN apk add --no-cache ffmpeg deno
RUN addgroup -g 1000 harvestarr && adduser -D -H -u 1000 -G harvestarr harvestarr \
    && mkdir /config && chown harvestarr:harvestarr /config
COPY --from=backend /app/.venv /app/.venv
COPY --from=frontend /src/dist /app/static
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    HARVESTARR_HOST=0.0.0.0 \
    HARVESTARR_STATIC_DIR=/app/static
ARG VERSION=0.0.0-dev
ENV HARVESTARR_VERSION=$VERSION
USER harvestarr
VOLUME /config
EXPOSE 8790
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD \
    wget -qO /dev/null "http://127.0.0.1:${HARVESTARR_PORT:-8790}${HARVESTARR_URL_BASE:-}/readyz" || exit 1
CMD ["harvestarr"]
