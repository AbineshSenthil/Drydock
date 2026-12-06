# TaskForge Certification Card — `click-response-file-expansion`

- **Status**: CERTIFIED
- **Domain / Mechanism**: `D2` / `TOKEN_PARSING`
- **Base Commit**: `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`
- **Harbor**: `0.25.0` (`verifier_mode=separate`)
- **Harbor Lint (`--select ALL`)**: PASS
- **Baseline (`nop`) Reward**: `0.0`
- **Oracle (`oracle`) Reward**: `1.0`
- **Test Matrix**: `2410` P2P regression + `11` F2P acceptance
- **Random-Order Seeds Passed**: `[42, 1337, 9001]`
- **LLM Cost**: `$0.0117` | **Wall Time**: `279.46s`

## Bidirectional Traceability & Spec Sufficiency

- Requirement Coverage: `100.0%`
- Spec Sufficiency Score: `0.900`
- Orphan Tests: `0` | Spec Leakage Tokens: `0`

## Diff-Scoped AST Mutation Testing

- Raw Mutation Score: `94.1%` | Effective (Meta ACH): `100.0%` (killed=16, timeout_killed=0, survived=1, equivalent_skipped=16, infra_errors=0)
- Timeout Ratio: `0.0%` | Hardening Rounds: `1`

## Gate Execution Log

| Gate | Status | Duration (s) | Summary |
|---|---:|---:|---|
| `patch_git_apply_check` | PASS | 0.050 | git apply --check passed |
| `python_security_ast` | PASS | 0.021 | No forbidden network, dynamic-exec, or credential patterns |
| `python_security_ast` | PASS | 0.003 | No forbidden network, dynamic-exec, or credential patterns |
| `click_unix_allowed_imports` | PASS | 0.016 | All eager module imports obey Click's 26-module Unix allow-list |
| `click_ruff_check` | PASS | 0.030 | click_ruff_check passed |
| `click_mypy_strict` | PASS | 1.732 | click_mypy_strict passed |
| `click_pyright_verifytypes` | PASS | 1.389 | click_pyright_verifytypes passed |
| `feature_test_hygiene` | PASS | 0.001 | Feature test hygiene passed (8 test functions) |
| `python_security_ast` | PASS | 0.001 | No forbidden network, dynamic-exec, or credential patterns |
| `traceability_and_spec_sufficiency` | PASS | 0.100 | coverage=100%, sufficiency=0.900 |
| `package_lf_only` | PASS | 0.002 | All package files are strictly LF |
| `harbor_package_purity` | PASS | 0.001 | Harbor task package structure is 100% pure |
| `harbor_lint` | PASS | 0.018 | harbor lint --select ALL passed with 0 findings |
| `harbor_nop_baseline` | PASS | 32.485 | nop reward=0.0 (reason=no_feature_tests_passed) |
| `harbor_oracle_solution` | PASS | 31.167 | oracle reward=1.0 (reason=all_tests_passed) |
| `random_order_independence` | PASS | 2.751 | Passed 3/3 pytest-randomly seeds ([42, 1337, 9001]) |
| `random_order_independence` | PASS | 2.502 | Passed 3/3 pytest-randomly seeds ([42, 1337, 9001]) |
| `harbor_nop_baseline` | PASS | 31.743 | nop reward=0.0 (reason=no_feature_tests_passed) |
| `harbor_oracle_solution` | PASS | 31.908 | oracle reward=1.0 (reason=all_tests_passed) |
| `ast_mutation_testing` | PASS | 18.226 | mutation_score=88.2% (15/17) |
