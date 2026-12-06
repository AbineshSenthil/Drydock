#!/usr/bin/env bash
set -uo pipefail

cd /app
mkdir -p /logs/verifier /run/verifier_sealed

# Barrier 4: Lock hidden verifier tests and container-local sealed staging strictly to root
chown -R root:root /tests /run/verifier_sealed 2>/dev/null || true
chmod 0700 /tests /run/verifier_sealed 2>/dev/null || true
chown -R root:root /logs/verifier 2>/dev/null || true
chmod 0700 /logs/verifier 2>/dev/null || true

export PYTHONDONTWRITEBYTECODE=1
export PYTHONUNBUFFERED=1
export PYTHONNOUSERSITE=1

exec python3 -B /tests/_taskforge_supervisor.py --feature-test "test_feature_click_nushell_completion_backend.py"
