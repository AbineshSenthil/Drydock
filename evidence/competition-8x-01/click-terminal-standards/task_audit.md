# TaskForge Certification Card — `click-terminal-standards`

- **Status**: CERTIFIED
- **Domain / Mechanism**: `D7` / `TERMUI_INTERACTION`
- **Base Commit**: `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`
- **Harbor**: `0.25.0` (`verifier_mode=separate`)
- **Harbor Lint (`--select ALL`)**: PASS
- **Baseline (`nop`) Reward**: `0.0`
- **Oracle (`oracle`) Reward**: `1.0`
- **Test Matrix**: `2410` P2P regression + `6` F2P acceptance
- **Random-Order Seeds Passed**: `[42, 1337, 9001]`
- **LLM Cost**: `$0.0149` | **Wall Time**: `285.78s`

## Bidirectional Traceability & Spec Sufficiency

- Requirement Coverage: `100.0%`
- Spec Sufficiency Score: `1.000`
- Orphan Tests: `0` | Spec Leakage Tokens: `0`

## Diff-Scoped AST Mutation Testing

- Raw Mutation Score: `100.0%` | Effective (Meta ACH): `100.0%` (killed=40, timeout_killed=0, survived=0, equivalent_skipped=15, infra_errors=0)
- Timeout Ratio: `0.0%` | Hardening Rounds: `1`

## Gate Execution Log

| Gate | Status | Duration (s) | Summary |
|---|---:|---:|---|
| `patch_git_apply_check` | PASS | 0.050 | git apply --check passed |
| `python_security_ast` | PASS | 0.005 | No forbidden network, dynamic-exec, or credential patterns |
| `python_security_ast` | PASS | 0.000 | No forbidden network, dynamic-exec, or credential patterns |
| `python_security_ast` | PASS | 0.004 | No forbidden network, dynamic-exec, or credential patterns |
| `click_unix_allowed_imports` | PASS | 0.003 | All eager module imports obey Click's 26-module Unix allow-list |
| `click_ruff_check` | PASS | 0.024 | click_ruff_check passed |
| `click_mypy_strict` | PASS | 1.610 | click_mypy_strict passed |
| `click_pyright_verifytypes` | PASS | 1.295 | click_pyright_verifytypes passed |
| `python_security_ast` | PASS | 0.001 | No forbidden network, dynamic-exec, or credential patterns |
| `feature_test_hygiene` | PASS | 0.003 | Feature test hygiene passed (6 test functions) |
| `package_lf_only` | PASS | 0.005 | All package files are strictly LF |
| `harbor_package_purity` | PASS | 0.002 | Harbor task package structure is 100% pure |
| `harbor_lint` | PASS | 0.305 | harbor lint --select ALL passed with 0 findings |
| `traceability_and_spec_sufficiency` | PASS | 0.050 | coverage=100%, sufficiency=1.000 |
| `harbor_nop_baseline` | PASS | 60.776 | nop reward=0.0 (reason=no_feature_tests_passed) |
| `harbor_oracle_solution` | PASS | 44.501 | oracle reward=1.0 (reason=all_tests_passed) |
| `random_order_independence` | PASS | 3.722 | Passed 3/3 pytest-randomly seeds ([42, 1337, 9001]) |
| `ast_mutation_testing` | PASS | 0.000 | mutation_score=100.0% (effective=100.0%, 40/40) |
