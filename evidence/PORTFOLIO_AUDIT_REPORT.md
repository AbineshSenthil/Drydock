# Drydock Portfolio Certification Report

- **Repository**: `pallets/click` @ `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`
- **Certified Tasks**: `8 / 8`
- **Distinct Domains**: `D1, D2, D3, D4, D5, D6, D7, D8`
- **Distinct Mechanisms**: `COMPLETION_PROTOCOL, CONSTRAINT_VALIDATION, DISPATCH_ROUTING, HELP_FORMATTING, TERMUI_INTERACTION, TEST_HARNESS_SIMULATION, TOKEN_PARSING, TYPE_CONVERSION`
- **Min Pairwise AST Symbol Distance**: `0.818`
- **Min Pairwise Semantic Distance**: `0.747`
- **Max Upstream Similarity**: `0.196`
- **Mean AST Mutation Score**: `95.2%` (Effective Meta ACH: `95.2%`)
- **Dual-Oracle (`SOLUTION=1` & `SOLUTION=2`)**: `8 / 8`
- **Per-REQ Semantic Wrong Twins**: `8 / 8`
- **BenchGuard 4-Artifact Audit (0 `must_fix`)**: `8 / 8`
- **Adversarial Sabotage Exploits Blocked**: `80 / 80`
- **Total LLM Cost**: `$0.1176`

## Task Validation Matrix

| Task Slug | Domain | Mechanism | Lint | `nop` | `oracle` | S2 Alt | Raw / Eff Mut | Wrong Twins | BenchGuard | Sabotage | Status |
|---|---|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| `click-declarative-constraints` | `D1` | `CONSTRAINT_VALIDATION` | PASS | `0.0` | `1.0` | `1.0` | 92.0% / 92.0% | 8/8 | 0 must_fix | 10/10 | CERTIFIED |
| `click-response-file-expansion` | `D2` | `TOKEN_PARSING` | PASS | `0.0` | `1.0` | `1.0` | 100.0% / 100.0% | 8/8 | 0 must_fix | 10/10 | CERTIFIED |
| `click-group-fallback-routing` | `D3` | `DISPATCH_ROUTING` | PASS | `0.0` | `1.0` | `1.0` | 90.0% / 90.0% | 8/8 | 0 must_fix | 10/10 | CERTIFIED |
| `click-duration-param-type` | `D4` | `TYPE_CONVERSION` | PASS | `0.0` | `1.0` | `1.0` | 90.0% / 90.0% | 8/8 | 0 must_fix | 10/10 | CERTIFIED |
| `click-declarative-option-panels` | `D5` | `HELP_FORMATTING` | PASS | `0.0` | `1.0` | `1.0` | 95.0% / 95.0% | 8/8 | 0 must_fix | 10/10 | CERTIFIED |
| `click-nushell-completion-backend` | `D6` | `COMPLETION_PROTOCOL` | PASS | `0.0` | `1.0` | `1.0` | 100.0% / 100.0% | 8/8 | 0 must_fix | 10/10 | CERTIFIED |
| `click-terminal-standards` | `D7` | `TERMUI_INTERACTION` | PASS | `0.0` | `1.0` | `1.0` | 100.0% / 100.0% | 8/8 | 0 must_fix | 10/10 | CERTIFIED |
| `click-scripted-stdin-sessions` | `D8` | `TEST_HARNESS_SIMULATION` | PASS | `0.0` | `1.0` | `1.0` | 95.0% / 95.0% | 8/8 | 0 must_fix | 10/10 | CERTIFIED |

## Executable N×N Cross-Task Orthogonality Matrix

- Diagonal all `1.0`: `True` | Off-diagonal all `0.0`: `True` | Passed: `True`

| F2P Suite \ Solution | `click-declarative-constraints` | `click-declarative-option-panels` | `click-duration-param-type` | `click-group-fallback-routing` | `click-nushell-completion-backend` | `click-response-file-expansion` | `click-scripted-stdin-sessions` | `click-terminal-standards` |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `click-declarative-constraints` | 1.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| `click-declarative-option-panels` | 0.00 | 1.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| `click-duration-param-type` | 0.00 | 0.00 | 1.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| `click-group-fallback-routing` | 0.00 | 0.00 | 0.00 | 1.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| `click-nushell-completion-backend` | 0.00 | 0.00 | 0.00 | 0.00 | 1.00 | 0.00 | 0.00 | 0.00 |
| `click-response-file-expansion` | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 1.00 | 0.00 | 0.00 |
| `click-scripted-stdin-sessions` | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 1.00 | 0.00 |
| `click-terminal-standards` | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 1.00 |

## Dual-Oracle Anti-Overfitting (`SOLUTION=1` vs `SOLUTION=2`)

| Task Slug | `SOLUTION=1` | `SOLUTION=2` | AST Divergence | Status |
|---|---:|---:|---:|---|
| `click-declarative-constraints` | `1.0` | `1.0` | `0.397` | PASS |
| `click-response-file-expansion` | `1.0` | `1.0` | `0.867` | PASS |
| `click-group-fallback-routing` | `1.0` | `1.0` | `0.857` | PASS |
| `click-duration-param-type` | `1.0` | `1.0` | `0.613` | PASS |
| `click-declarative-option-panels` | `1.0` | `1.0` | `0.742` | PASS |
| `click-nushell-completion-backend` | `1.0` | `1.0` | `0.619` | PASS |
| `click-terminal-standards` | `1.0` | `1.0` | `0.333` | PASS |
| `click-scripted-stdin-sessions` | `1.0` | `1.0` | `0.856` | PASS |

## Meta ACH Equivalent-Mutant Classification Table

| Task Slug | Mutant ID | Operator | Classification | Rationale |
|---|---|---|---|---|
| `click-declarative-constraints` | `core:L2256:COMP_OP_FLIP:1de9f15f` | `COMP_OP_FLIP` | `NON_EQUIVALENT` | Non-equivalent surviving mutant (requires stronger assertion). |
| `click-declarative-constraints` | `core:L2260:COMP_OP_FLIP:c2aab082` | `COMP_OP_FLIP` | `NON_EQUIVALENT` | Non-equivalent surviving mutant (requires stronger assertion). |
| `click-group-fallback-routing` | `core:L2121:BOUNDARY_SHIFT:91dec6ca` | `BOUNDARY_SHIFT` | `NON_EQUIVALENT` | Non-equivalent surviving mutant (requires stronger assertion). |
| `click-group-fallback-routing` | `core:L2159:CALL_ARG_DROP:3c173b19` | `CALL_ARG_DROP` | `NON_EQUIVALENT` | Non-equivalent surviving mutant (requires stronger assertion). |
| `click-duration-param-type` | `types:L543:BOOL_OP_SWAP:83709fcc` | `BOOL_OP_SWAP` | `NON_EQUIVALENT` | Non-equivalent surviving mutant (requires stronger assertion). |
| `click-duration-param-type` | `types:L544:RETURN_MUTATE:29ac41b3` | `RETURN_MUTATE` | `NON_EQUIVALENT` | Non-equivalent surviving mutant (requires stronger assertion). |
| `click-duration-param-type` | `types:L570:BOOL_OP_SWAP:968175db` | `BOOL_OP_SWAP` | `NON_EQUIVALENT` | Non-equivalent surviving mutant (requires stronger assertion). |
| `click-duration-param-type` | `types:L576:BOOL_OP_SWAP:632226b5` | `BOOL_OP_SWAP` | `NON_EQUIVALENT` | Non-equivalent surviving mutant (requires stronger assertion). |
| `click-declarative-option-panels` | `core:L2057:BOOL_OP_SWAP:587c8400` | `BOOL_OP_SWAP` | `NON_EQUIVALENT` | Non-equivalent surviving mutant (requires stronger assertion). |
| `click-declarative-option-panels` | `core:L2064:BOUNDARY_SHIFT:b6db153a` | `BOUNDARY_SHIFT` | `NON_EQUIVALENT` | Non-equivalent surviving mutant (requires stronger assertion). |
| `click-scripted-stdin-sessions` | `testing:L160:CALL_ARG_DROP:fbdd3589` | `CALL_ARG_DROP` | `NON_EQUIVALENT` | Non-equivalent surviving mutant (requires stronger assertion). |
| `click-scripted-stdin-sessions` | `testing:L242:BOOL_OP_SWAP:a6054e80` | `BOOL_OP_SWAP` | `NON_EQUIVALENT` | Non-equivalent surviving mutant (requires stronger assertion). |

## Live 3-Tier Multi-Turn Model Calibration (`T=2` turns, `k=5` trials, Unbiased Hypergeometric `pass^k`)

| Tier / Model | Solved | Trials | `pass@1` (95% Wilson CI) | `pass@k` | `pass^k` | Mean Reward | Goldilocks `[0.25,0.75]` | Cost (USD) |
|---|---:|---:|---:|---:|---:|---:|---|---:|
| Baseline (`nop`) | `0/8` | `0/40` | `0.0%` `[0.0%, 0.0%]` | `0.0%` | `0.0%` | `0.000` | FLOOR | `$0.0000` |
| Tier-1 Local 3B (Qwen2.5-Coder): `ollama/qwen2.5-coder:3b` | `0/8` | `0/40` | `0.0%` `[0.0%, 8.8%]` | `0.0%` | `0.0%` | `0.000` | OUT | `$0.0000` |
| Tier-2 Cloud Lite (Gemini 3.1): `gemini-3.1-flash-lite-preview` | `2/8` | `9/40` | `22.5%` `[12.3%, 37.5%]` | `25.0%` | `12.5%` | `0.574` | IN BAND | `$0.1750` |
| Tier-3 Cloud Strong (Gemini 3.5): `gemini-3.5-flash-lite` | `5/8` | `20/40` | `50.0%` `[35.2%, 64.8%]` | `62.5%` | `37.5%` | `0.715` | IN BAND | `$0.1985` |
| Reference (`oracle` S1+S2) | `8/8` | `40/40` | `100.0%` `[100.0%, 100.0%]` | `100.0%` | `100.0%` | `1.000` | CEILING | `$0.0000` |

### Pairwise Separation Significance (Fisher's Exact & McNemar Exact)

| Tier A | Tier B | Δ Trial Pass Rate | Two-Sided Fisher `p` | McNemar Exact `p` | Significant (`p < 0.05`) |
|---|---|---:|---:|---:|---|
| `ollama/qwen2.5-coder:3b` (0/40) | `gemini-3.1-flash-lite-preview` (9/40) | `+22.5 pp` | `0.002358` | `0.500000` | YES |
| `ollama/qwen2.5-coder:3b` (0/40) | `gemini-3.5-flash-lite` (20/40) | `+50.0 pp` | `0.000000` | `0.062500` | YES |
| `gemini-3.1-flash-lite-preview` (9/40) | `gemini-3.5-flash-lite` (20/40) | `+27.5 pp` | `0.019273` | `0.250000` | YES |

## Quality-Gate Rejection & Quarantine Audit Log

Total rejected/quarantined candidates logged: `6`.
