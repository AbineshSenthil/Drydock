#!/usr/bin/env bash
set -euo pipefail

cd /app
SOLUTION="${SOLUTION:-1}"
if [ "$SOLUTION" = "2" ] && [ -f /solution/solution_alt.patch ]; then
    PATCH="/solution/solution_alt.patch"
else
    PATCH="/solution/solution.patch"
fi

git apply --check --whitespace=nowarn "$PATCH"
git apply --whitespace=nowarn "$PATCH"
