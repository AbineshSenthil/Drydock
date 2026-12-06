FROM node:22-slim@sha256:be979e5523c76fa4d5ca4ebd3099078f220aa47ec39c48ad5b5df9314debd6eb

RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && npm install --prefix /opt/tools --no-audit --no-fund typescript@5.7.3 tsx@4.19.2

ENV PATH="/opt/tools/node_modules/.bin:$PATH"

WORKDIR /app

RUN git init /app \
    && git -C /app config core.autocrlf false \
    && git -C /app config core.eol lf \
    && git -C /app remote add origin "https://github.com/colinhacks/zod.git" \
    && git -C /app fetch --depth 1 origin "e30870369d5b8f31ff4d0130d4439fd997deb523" \
    && git -C /app checkout --detach FETCH_HEAD \
    && test "$(git -C /app rev-parse HEAD)" = "e30870369d5b8f31ff4d0130d4439fd997deb523" \
    && rm -rf /app/.git \
    && rm -rf /app/src

COPY . /tests/
RUN chmod 0700 /tests/test.sh
