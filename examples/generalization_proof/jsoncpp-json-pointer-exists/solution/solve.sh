#!/usr/bin/env bash
set -euo pipefail
cd /app
git apply /solution/solution.patch
cmake --build /app/build -j2
