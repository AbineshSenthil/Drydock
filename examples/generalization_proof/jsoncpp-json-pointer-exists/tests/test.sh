#!/usr/bin/env bash
set -uo pipefail
cd /app
mkdir -p /logs/verifier

# Rebuild library + run upstream CTest baseline (P2P)
if ! cmake --build /app/build -j2 > /logs/verifier/build.log 2>&1; then
    echo "0.0" > /logs/verifier/reward.txt
    echo '{"reason": "cmake_build_failed", "reward": 0.0}' > /logs/verifier/grading_summary.json
    exit 0
fi

if ! ctest --test-dir /app/build --output-on-failure > /logs/verifier/p2p_ctest.log 2>&1; then
    echo "0.0" > /logs/verifier/reward.txt
    echo '{"reason": "p2p_ctest_failed", "reward": 0.0}' > /logs/verifier/grading_summary.json
    exit 0
fi

# Compile and run F2P feature acceptance test
if ! g++ -std=c++17 -I/app/include /tests/test_feature_json_pointer.cpp /app/build/lib/libjsoncpp.a -o /tmp/test_json_pointer > /logs/verifier/f2p_compile.log 2>&1; then
    echo "0.0" > /logs/verifier/reward.txt
    echo '{"reason": "f2p_compile_failed", "reward": 0.0}' > /logs/verifier/grading_summary.json
    exit 0
fi

if /tmp/test_json_pointer > /logs/verifier/f2p_run.log 2>&1; then
    echo "1.0" > /logs/verifier/reward.txt
    echo '{"reason": "all_tests_passed", "reward": 1.0, "adapter": "jsoncpp-cpp17"}' > /logs/verifier/grading_summary.json
else
    echo "0.0" > /logs/verifier/reward.txt
    echo '{"reason": "f2p_assertions_failed", "reward": 0.0, "adapter": "jsoncpp-cpp17"}' > /logs/verifier/grading_summary.json
fi
