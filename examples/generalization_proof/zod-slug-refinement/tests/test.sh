#!/usr/bin/env bash
set -uo pipefail
cd /app
mkdir -p /logs/verifier

cp /tests/test_feature_zod_slug.test.ts /app/src/__tests__/test_feature_zod_slug.test.ts
trap 'rm -f /app/src/__tests__/test_feature_zod_slug.test.ts' EXIT

# P2P baseline check: strict TypeScript compile of entire Zod library
if ! tsc --noEmit --target ES2020 --module commonjs --moduleResolution node --skipLibCheck src/index.ts > /logs/verifier/tsc.log 2>&1; then
    echo "0.0" > /logs/verifier/reward.txt
    echo '{"reason": "typescript_compile_failed", "reward": 0.0, "adapter": "zod-typescript"}' > /logs/verifier/grading_summary.json
    exit 0
fi

# F2P acceptance suite via tsx + node:test
if tsx --test src/__tests__/test_feature_zod_slug.test.ts > /logs/verifier/f2p_node_test.log 2>&1; then
    echo "1.0" > /logs/verifier/reward.txt
    echo '{"reason": "all_tests_passed", "reward": 1.0, "adapter": "zod-typescript"}' > /logs/verifier/grading_summary.json
else
    echo "0.0" > /logs/verifier/reward.txt
    echo '{"reason": "feature_tests_failed", "reward": 0.0, "adapter": "zod-typescript"}' > /logs/verifier/grading_summary.json
fi
