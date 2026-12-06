# TaskForge Certification Card — `click-duration-param-type`

- **Status**: CERTIFIED
- **Domain / Mechanism**: `D4` / `TYPE_CONVERSION`
- **Base Commit**: `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`
- **Harbor**: `0.25.0` (`verifier_mode=separate`)
- **Harbor Lint (`--select ALL`)**: PASS
- **Baseline (`nop`) Reward**: `0.0`
- **Oracle (`oracle`) Reward**: `1.0`
- **Test Matrix**: `2410` P2P regression + `11` F2P acceptance
- **Random-Order Seeds Passed**: `[42, 1337, 9001]`
- **LLM Cost**: `$0.0077` | **Wall Time**: `162.91s`

## Bidirectional Traceability & Spec Sufficiency

- Requirement Coverage: `100.0%`
- Spec Sufficiency Score: `0.900`
- Orphan Tests: `0` | Spec Leakage Tokens: `0`

## Diff-Scoped AST Mutation Testing

- Mutation Score: `90.0%` (killed=36, timeout_killed=0, survived=4, equivalent_skipped=55, infra_errors=0)
- Timeout Ratio: `0.0%` | Hardening Rounds: `0`

## Gate Execution Log

| Gate | Status | Duration (s) | Summary |
|---|---:|---:|---|
| `patch_git_apply_check` | PASS | 0.050 | git apply --check passed |
| `python_security_ast` | PASS | 0.001 | No forbidden network, dynamic-exec, or credential patterns |
| `python_security_ast` | PASS | 0.013 | No forbidden network, dynamic-exec, or credential patterns |
| `click_unix_allowed_imports` | PASS | 0.009 | All eager module imports obey Click's 26-module Unix allow-list |
| `click_ruff_check` | PASS | 0.034 | click_ruff_check passed |
| `click_mypy_strict` | PASS | 2.340 | click_mypy_strict passed |
| `click_pyright_verifytypes` | PASS | 1.929 | click_pyright_verifytypes passed |
| `feature_test_hygiene` | PASS | 0.002 | Feature test hygiene passed (10 test functions) |
| `python_security_ast` | PASS | 0.001 | No forbidden network, dynamic-exec, or credential patterns |
| `traceability_and_spec_sufficiency` | PASS | 0.100 | coverage=100%, sufficiency=0.900 |
| `package_lf_only` | PASS | 0.002 | All package files are strictly LF |
| `harbor_package_purity` | PASS | 0.001 | Harbor task package structure is 100% pure |
| `harbor_lint` | PASS | 0.019 | harbor lint --select ALL passed with 0 findings |
| `harbor_nop_baseline` | PASS | 36.413 | nop reward=0.0 (reason=no_feature_tests_passed) |
| `harbor_oracle_solution` | PASS | 32.912 | oracle reward=1.0 (reason=all_tests_passed) |
| `random_order_independence` | PASS | 2.723 | Passed 3/3 pytest-randomly seeds ([42, 1337, 9001]) |
| `ast_mutation_testing` | PASS | 41.037 | mutation_score=90.0% (36/40) |
