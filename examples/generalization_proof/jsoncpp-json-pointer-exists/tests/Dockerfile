FROM gcc:14-bookworm@sha256:5e927c284bf55a7dc796262e311a0703344f62f41f5621eb56843111b1d37e15

RUN apt-get update \
    && apt-get install -y --no-install-recommends git cmake ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

RUN git init /app \
    && git -C /app config core.autocrlf false \
    && git -C /app config core.eol lf \
    && git -C /app remote add origin "https://github.com/open-source-parsers/jsoncpp.git" \
    && git -C /app fetch --depth 1 origin "89e2973c754a9c02a49974d839779b151e95afd6" \
    && git -C /app checkout --detach FETCH_HEAD \
    && test "$(git -C /app rev-parse HEAD)" = "89e2973c754a9c02a49974d839779b151e95afd6" \
    && rm -rf /app/.git \
    && cmake -S /app -B /app/build -DJSONCPP_WITH_TESTS=ON -DBUILD_SHARED_LIBS=OFF -DCMAKE_BUILD_TYPE=Release \
    && rm -rf /app/include/json /app/src/lib_json

COPY . /tests/
RUN chmod 0700 /tests/test.sh
