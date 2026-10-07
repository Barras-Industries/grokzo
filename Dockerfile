# Grokzo: one small image. Python 3.13 slim, dependencies locked by uv, runs as an unprivileged user.
FROM python:3.13-slim-trixie AS build
COPY --from=ghcr.io/astral-sh/uv:0.12.18 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project
COPY src ./src
RUN uv sync --locked --no-dev

FROM python:3.13-slim-trixie
ARG GROKZO_BUILD_COMMIT=unknown
ENV GROKZO_BUILD_COMMIT=$GROKZO_BUILD_COMMIT
LABEL org.opencontainers.image.revision=$GROKZO_BUILD_COMMIT
RUN useradd --system --uid 10001 --home-dir /app --shell /usr/sbin/nologin grokzo \
    && mkdir -p /data && chown grokzo /data
WORKDIR /app
COPY --from=build --chown=root:root /app /app
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    GROKZO_DB_PATH=/data/grokzo.sqlite3 \
    GROKZO_HOST=0.0.0.0 \
    GROKZO_PORT=8000
USER grokzo
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4).status == 200 else 1)"]
CMD ["grokzo", "serve"]
