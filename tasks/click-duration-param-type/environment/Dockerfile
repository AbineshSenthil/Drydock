FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && useradd -m -u 1000 -s /bin/bash agent

WORKDIR /app

RUN git init /app \
    && git -C /app config core.autocrlf false \
    && git -C /app config core.eol lf \
    && git -C /app remote add origin "https://github.com/pallets/click.git" \
    && git -C /app fetch --depth 1 origin "cf19179e8e2fd54c601378cec9e0d21bb12b6fb1" \
    && git -C /app checkout --detach FETCH_HEAD \
    && test "$(git -C /app rev-parse HEAD)" = "cf19179e8e2fd54c601378cec9e0d21bb12b6fb1" \
    && rm -rf /app/.git \
    && git init -q /app \
    && git -C /app config core.autocrlf false \
    && git -C /app config core.eol lf \
    && git -C /app config user.email "baseline@taskforge.local" \
    && git -C /app config user.name "TaskForge Baseline" \
    && git -C /app add -A \
    && git -C /app commit -q -m "click 8.5.1 clean baseline" \
    && pip install --no-cache-dir \
        flit-core==3.12.0 \
        pytest==9.0.2 \
        pytest-randomly==4.0.1 \
        pytest-xdist==3.8.0 \
    && pip install --no-cache-dir --no-build-isolation --no-deps -e /app

RUN chown -R agent:agent /app

USER agent
