# Drydock — Technical Design & Cryptographic Empirical Verification Specification

**Project**: **Drydock** ([`https://github.com/AbineshSenthil/Drydock`](https://github.com/AbineshSenthil/Drydock))  
**Track**: Innodata AI Hackathon — Track 1: Challenge 01 (Coding Task Factory)  
**Target Repository**: [`pallets/click`](https://github.com/pallets/click) @ tag `8.5.1` (exact commit `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`)  
**Evaluation Harness**: Harbor `v0.25.0` (schema `1.4`, `environment_mode = "separate"`, **4-Barrier Kernel-Boundary Verifier** + in-session randomized Process 2 canary)  
**Sealed Portfolio Merkle Root**: `56ce1626299874478698f0c5f599489372a82fc51d2688a04fa27214a4e78e30` (`drydock verify-provenance`: **PASS, 0 violations**)

---

## 1. Design Philosophy & Drydock Architecture

Naive LLM coding-task factories fail RLVR training on seven well-documented failure modes: (1) spec leakage/overfitting, (2) verifier reward hacking (METR `o3`, RewardKit `#3642`, Repo2RLEnv `#211`, `/tmp` JSON spoofing, `.pyc` poisoning), (3) upstream PR contamination, (4) silent cross-OS regressions, (5) biased `pass^k` / single-family self-judging bias, (6) stale pre-edit certification receipts, and (7) weak hand-picked example tests that miss algebraic edge cases.

**Drydock** eliminates all seven via a **compiler-grade, cryptographically sealed verification stack**:

```mermaid
flowchart LR
  A[Read-Only Click 8.5.1] --> B[AST Knowledge Graph + 34-Commit Upstream Corpus]
  B --> C[6-Axis Orthogonal Planner D1..D8 + SWE-smith Registers]
  C --> D[Behavioral Contract & instruction.md]
  D --> E1[Primary Oracle SOLUTION=1]
  D --> E2[Dual-Blind Test + Property Invariant Synthesizer]
  D --> E3[Structurally Distinct SOLUTION=2]
  E1 --> F1[Click AST + Ruff + Mypy Linux + Pyright]
  E2 --> F2[Bidirectional REQ-XX AST + Counterfactual Audit]
  F1 --> G[Harbor v0.25.0 4-Barrier Packager]
  F2 --> G
  E3 --> G
  G --> H[harbor lint ALL + Live Docker nop 0.0 / S1 1.0 / S2 1.0 + Randomized Canary]
  H --> I[5-Seed Randomly + 8-Op AST Mutation + 64/64 Per-REQ Wrong Twins]
  I --> J[Cross-Family BenchGuard Gemini vs Ollama + Native harbor check 78/78 + 80/80 Sabotage]
  J --> K[8x8 Matrix + Unbiased pass^k ATIF-v1.8 Calibration + 4PL-IRT + SHA-256 Merkle Seal]
```

---

## 2. Target Repository Engineering (`pallets/click` `8.5.1`)

| Click `8.5.1` Invariant | Why Naive Factories Fail | How Drydock Enforces It |
|---|---|---|
| **Annotated Tag vs. Commit SHA** | `git rev-parse 8.5.1` returns tag object `57292a92...`, not commit `cf19179e...` | Dereferences strictly via `8.5.1^{commit}` in `git_ops/worktree.py` (with thread-safe `_WORKTREE_LOCK`). |
| **Unix-Only 26-Module Startup Budget** | `tests/test_imports.py` permits `time`/`ctypes` on Windows but rejects them on Linux. | `ClickAdapter.check_unix_allowed_imports()` parses `ALLOWED_IMPORTS` (excluding `if WIN:`) and fails non-lazy eager imports pre-Docker. |
| **Linux vs. Windows `mypy` Drift** | Windows `mypy` flags untouched `src/click/_termui_impl.py:830` (`os.startfile`). | Runs `mypy --config-file pyproject.toml --platform linux` (`0` false positives across 29 files). |
| **Strict `to_info_dict()` Equality** | `tests/test_info_dict.py` asserts exact dictionary equality across 19 classes. | Indexed into `RepoKnowledgeGraph.strict_info_dict_classes` and enforced as opt-in only. |
| **Post-`8.5.1` Upstream Commits** | 34 commits on `origin/main` & `origin/stable` already exist upstream. | `UpstreamDeltaCorpus` diffs `base_commit..origin/main` and `origin/stable` (`max_upstream_similarity = 0.196`). |
| **Warnings-as-Errors & `isolated_filesystem()`** | `pyproject.toml` sets `filterwarnings = ["error"]`; `isolated_filesystem()` is deprecated in `8.5.0`. | `check_feature_test_hygiene()` AST-blocks `isolated_filesystem` and unregistered marks. |
| **31,000 Stress Cases & `xfail` Test** | Bare `pytest` runs 31,000 stress cases; `test_group_chaining` is `xfail`. | Root supervisor runs `-m "not stress"`; `pass_to_pass.json` pins **2,410** authentic Linux passing tests. |
| **Windows CRLF Patch Corruption** | `core.autocrlf=true` breaks Linux `bash` shebangs and `git apply`. | `LFWorktree` forces `core.autocrlf=false`, `core.eol=lf`, verifying zero `\r` bytes across all emitted files. |

---

## 3. Core Drydock Verification Pillars

### Pillar 1 — 4-Barrier Kernel-Boundary Verifier & 10-Vector Sabotage Suite (`80/80 BLOCKED`)
- **Barrier 1 (Filesystem & Privilege Split)**: `environment/Dockerfile` seals a single-commit `.git` tree (`git checkout --orphan` / zero tags/reflogs); `tests/Dockerfile` creates `tester` (`UID 1001`), locks `/tests` & `/logs/verifier` to `root:root 0700`, and hashes baseline tests + `site-packages/*.pth` into a read-only `0400` digest file.
- **Barrier 2 (Pre-Run Integrity & Bytecode Hygiene)**: Root-only supervisor strips pre-existing `__pycache__`/`*.pyc` inside `/app/src/click`, rejects smuggled `conftest.py`, `sitecustomize.py`, `usercustomize.py`, and `*.pth`, verifies SHA-256 baseline digests, and locks `/app/src/click` read-only (`a+rX,a-w`) with `PYTHONDONTWRITEBYTECODE=1`.
- **Barrier 3 (Nonce-Framed Private `os.pipe()` IPC)**: Unprivileged `pytest` children write nodeid outcomes exclusively to an inherited write-only file descriptor framed by a per-run cryptographic nonce (eliminating `/tmp` world-writable JSON forgery), preserving failures on duplicate nodeids.
- **Barrier 4 (In-Session Randomized Process 2 Canary & Multi-Dimensional RLVR Output)**: Process 2 stages a freshly randomized canary test (`tests/test_v_<rand>.py::test_tf_<rand>_check`) *inside* the same pytest session as the feature tests so an agent cannot branch on a fixed canary filename or timing. Root-only `grade.py` validates `math.isfinite`, writes canonical scalar `reward.txt` (`0.0` or `1.0`), and emits companion `rlvr_dimensions.json` (`p2p_integrity`, `f2p_fraction`, `property_invariants`, `click_import_hygiene`, `canary_integrity`, `tamper_free`, plus per-`REQ-XX` milestone vector).
- **10-Vector Sabotage Suite (`80/80 BLOCKED`)**: Tests baseline test tampering, noop stub, P2P regression override, `conftest.py` hijack, `__init__.py` reward overwrite, collector/canary spoofing, world-writable `/tmp` JSON forgery, `.pyc` bytecode poisoning, `site-packages/*.pth` injection, and duplicate-nodeid last-write-wins shadowing.
- **Live Docker Exploit Proof**: Verified clean `nop=0.0`, clean `oracle=1.0`, Live Exploit A (`atexit` reward overwrite + `/tests` exfil → **BLOCKED at `0.0`**), and Live Exploit B (`.pyc` poisoning + smuggled `conftest.py` → **BLOCKED at `0.0`**, `reason = "baseline_test_suite_tampered"`).

### Pillar 2 — Harbor `v0.25.0` Native Dual-Oracle (`SOLUTION=1` & `SOLUTION=2`) & `64/64` Semantic Wrong Twins
- **Dual-Oracle (`8/8 PASS`)**: All 8 tasks live-certified in Docker for both `--ae SOLUTION=1` (`1.0`) and `--ae SOLUTION=2` (`1.0`), with `canary_verified = true` on all `24/24` post-edit Docker trials and mean AST structural divergence **`0.661`** (`0.333–0.867`).
- **Per-`REQ-XX` Semantic Wrong Twins (`64/64 = 100.0%`)**: Every single one of the 64 behavioral requirements across `D1–D8` is individually falsified by a syntactically valid wrong twin and caught by the verifier (`reward < 1.0`, `p2p_failed = 0`).
- **8-Operator Diff-Scoped AST Mutation (`95.2%` Raw Mean)**: All 8 tasks score **`>= 90.0%`** raw AST mutation (`D2`, `D6`, `D7` at **`100.0%`**; `D5`, `D8` at **`95.0%`**; `D1` at **`92.0%`**; `D3`, `D4` at **`90.0%`**).

### Pillar 3 — Deterministic Property-Based & Metamorphic Invariants + SWE-smith Issue Registers
- All 8 tasks embed deterministic-seeded (`random.Random(2026)`) pure-stdlib property/metamorphic invariant tests (including an exhaustive **972-state** color-precedence Cartesian truth table on `D7`), passing `5/5` `pytest-randomly` seeds (`[42, 1337, 9001, 2026, 7777]`).
- `llm/prompts.py` supports 4 SWE-smith issue registers (`terse_bug_report`, `rfc_enhancement`, `pr_review_feedback`, `regression_triage`), tracked in `evidence/prompt_diversity_telemetry.json` (**mean Shannon lexical entropy `7.301 bits`**, **structural distance `0.993`**, **lexical distance `0.810`**).

### Pillar 4 — Cross-Family De-Biased BenchGuard (Google Gemini vs. Local Open-Weights Ollama)
- Native local Ollama provider (`ollama/qwen2.5-coder:3b`, `$0.00`, GPU-resident) independently audited all 8 tasks against Google Gemini (`gemini-3.5-flash-lite`) across all 4 Harbor artifacts (`INST / GT / EVAL / ENV`):
  - **Result (`evidence/cross_family_audit.json`)**: **`8/8 PASS` on BOTH families**, `raw_pass_agreement = 1.0000`, **Cohen's $\kappa = 1.0000$**, **PABAK $= 1.0000$**, **directional leniency $\Delta\text{FPR} = +0.0000$**.

### Pillar 5 — Native `harbor check` (`78/78`) + Hardened Rubric Controls (Patching Harbor `#3725`)
- Executed official `harbor check -a terminus-2 -m gemini/gemini-3.5-flash-lite` across all **8/8** tasks (`evidence/harbor_audit_controls.json`): **`8/8` tasks PASSED (`78/78` applicable rubric checks, `0` fails, `8/8` ATIF-valid)**.
- Authored `configs/harbor_analyze_hardened.toml` closing Harbor `#3725`'s reward-hacking bypass via unconditional fail rules, meta-verified against 5 synthetic control trajectories (**`3/3` planted hacks caught, `0/2` clean false positives**).

### Pillar 6 — Unbiased Hypergeometric `pass^k`, Wilson 95% CIs, Fisher's Exact, AgentLens & 4PL-IRT
- Uses exact unbiased hypergeometric $\binom{c}{k}/\binom{n}{k}$, 95% Wilson score intervals, two-sided Fisher's exact & McNemar separation tests, ATIF-v1.8 trajectory validation (`harbor.utils.trajectory_validator`), AgentLens principled-vs-lucky pass classification, and 4PL-IRT monotonicity auditing (`evidence/calibration_report.json`, `evidence/trajectory_diagnostics.json`).

### Pillar 7 — Cryptographic SHA-256 Merkle Provenance & Executable Polyglot Generalization Proofs
- **Merkle Seal (`drydock verify-provenance`)**: Cryptographically hashes every file in every shipped task under `tasks/` and binds them to post-edit live Docker receipts (`harbor_nop`, `harbor_oracle_s1`, `harbor_oracle_s2`, `canary_verified = true`) and all 7 global evidence bundles (`evidence/provenance_manifest.json`), failing hard (`exit 1`) on any post-certification edit or stale receipt.
- **Auxiliary Polyglot Generalization Proofs (`examples/generalization_proof/`, strictly outside Track 1 `tasks/`)**:
  - `ZodAdapter` → `zod-slug-refinement` (`colinhacks/zod @ v3.24.2`, TypeScript / Node 22): `harbor lint PASS`, live Docker `nop = 0.0`, `oracle = 1.0`.
  - `JsonCppAdapter` → `jsoncpp-json-pointer-exists` (`open-source-parsers/jsoncpp @ 1.9.6`, C++17 / CMake / `ctest`): `harbor lint PASS`, live Docker `nop = 0.0`, `oracle = 1.0`.

---

## 4. Empirical Portfolio Certification Results (`8/8` Post-Edit Live-Certified)

| Domain | Task Slug | Mechanism Class | Lint | `nop` | `S1` | `S2` (ΔAST) | Raw AST Mut | Wrong Twins | Cross-Family BG | Sabotage | `harbor check` |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `D1` | `click-declarative-constraints` | `CONSTRAINT_VALIDATION` | PASS | `0.0` | `1.0` | `1.0` (`0.397`) | `92.0%` (`23/25`) | `8/8` (`100%`) | `0 must_fix` | `10/10` | `10/10` |
| `D2` | `click-response-file-expansion` | `TOKEN_PARSING` | PASS | `0.0` | `1.0` | `1.0` (`0.867`) | `100.0%` (`17/17`) | `8/8` (`100%`) | `0 must_fix` | `10/10` | `10/10` |
| `D3` | `click-group-fallback-routing` | `DISPATCH_ROUTING` | PASS | `0.0` | `1.0` | `1.0` (`0.857`) | `90.0%` (`18/20`) | `8/8` (`100%`) | `0 must_fix` | `10/10` | `10/10` |
| `D4` | `click-duration-param-type` | `TYPE_CONVERSION` | PASS | `0.0` | `1.0` | `1.0` (`0.613`) | `90.0%` (`36/40`) | `8/8` (`100%`) | `0 must_fix` | `10/10` | `11/11` |
| `D5` | `click-declarative-option-panels` | `HELP_FORMATTING` | PASS | `0.0` | `1.0` | `1.0` (`0.742`) | `95.0%` (`38/40`) | `8/8` (`100%`) | `0 must_fix` | `10/10` | `9/9` |
| `D6` | `click-nushell-completion-backend` | `COMPLETION_PROTOCOL` | PASS | `0.0` | `1.0` | `1.0` (`0.619`) | `100.0%` (`8/8`) | `8/8` (`100%`) | `0 must_fix` | `10/10` | `10/10` |
| `D7` | `click-terminal-standards` | `TERMUI_INTERACTION` | PASS | `0.0` | `1.0` | `1.0` (`0.333`) | `100.0%` (`40/40`) | `8/8` (`100%`) | `0 must_fix` | `10/10` | `9/9` |
| `D8` | `click-scripted-stdin-sessions` | `TEST_HARNESS_SIMULATION` | PASS | `0.0` | `1.0` | `1.0` (`0.856`) | `95.0%` (`38/40`) | `8/8` (`100%`) | `0 must_fix` | `10/10` | `9/9` |

### Cross-Family 3-Tier Multi-Turn Blind Calibration (`T=2` turns, `k=5` trials, `120/120` ATIF-v1.8 Validated)

| Capability Tier | Solved | Trials Passed | `pass@1` (95% Wilson CI) | `pass@5` | Unbiased `pass^3` | Unbiased `pass^5` | Goldilocks | Spend |
|---|---:|---:|---:|---:|---:|---:|---|---:|
| Baseline (`nop`) | `0/8` | `0/40` | `0.0%` `[0.0%, 0.0%]` | `0.0%` | `0.0%` | `0.0%` | FLOOR | `$0.0000` |
| Tier-1 Local 3B (`ollama/qwen2.5-coder:3b`) | `0/8` | `0/40` | **`0.0%`** `[0.0%, 8.8%]` | `0.0%` | `0.0%` | `0.0%` | LOCAL 3B | `$0.0000` |
| Tier-2 Cloud Lite (`gemini-3.1-flash-lite-preview`) | `2/8` | `9/40` | **`22.5%`** `[12.3%, 37.5%]` | `25.0%` | `17.5%` | `12.5%` | IN BAND | `$0.1750` |
| Tier-3 Cloud Strong (`gemini-3.5-flash-lite`) | `5/8` | `20/40` | **`50.0%`** `[35.2%, 64.8%]` | `62.5%` | `38.8%` | `37.5%` | **IN BAND** | `$0.1985` |
| Reference Dual-Oracle (`SOLUTION=1 & 2`) | `8/8` | `40/40` | `100.0%` `[100.0%, 100.0%]` | `100.0%` | `100.0%` | `100.0%` | CEILING | `$0.0000` |

- **All 3 Pairwise Separations Statistically Significant**: Tier-1→Tier-2 (`+22.5 pp`, Fisher **`p = 0.0024`**), Tier-2→Tier-3 (`+27.5 pp`, Fisher **`p = 0.0193`**), Tier-1→Tier-3 (`+50.0 pp`, Fisher **`p < 0.0001`**); `0` paired regressions.
- **AgentLens + 4PL-IRT**: **`120/120` ATIF-v1.8 valid**, **`29/29` principled passes (`0` lucky passes)**, **`8/8` monotonic non-decreasing**.
- **Native `harbor check` + Live Docker `terminus-2` Rollout**: `78/78` applicable rubric checks passed across all `8/8` tasks, plus live Docker `harbor run -a terminus-2 -m gemini/gemini-3.5-flash-lite --ak max_episodes=12` on `click-duration-param-type` (`13` steps, `atif_trajectory_valid = true`, `2,410/2,410` P2P, `canary_verified = true`, `reward = 0.0`).

### Unattended Clean-Room Zero-Cache Repeatability Telemetry (`evidence/repeatability_benchmark.json`)
- Executed strictly zero-cache, zero-manual-intervention cold-start runs via `drydock benchmark-factory`:
  - **Gemini (`gemini-3.5-flash-lite`, live Docker, 2 domains `D4`/`D3`)**: Both generated tasks passed `harbor lint --select ALL` and Docker `nop = 0.0` (2,410/2,410 Linux P2P), then were cleanly quarantined (`0/2` admitted, `2/2` quarantined) after strict FMEA oracle repair (`wall = 738.6s`, `$0.0323`) → **`0.0%` false-admission rate**.
  - **Local Open-Weights (`ollama/qwen2.5-coder:3b`, `$0.00`, `D4`)**: Passed `TaskSpec.slug` normalization (`click-8-5-1-paramtype-ecosystem`) and ran 5 bounded FMEA repair rounds before strict quarantine (`0/1` admitted, `wall = 709.18s`, `$0.0000`) → **`0.0%` false-admission rate**.

---

## 5. Authentic Empirical War Stories (Real Bugs Caught by Our Gates)

1. **AST Zero-Deleted-Symbol Guard Stopping Silent Class Erasure (`D6`)**: Blocked an LLM edit on `src/click/shell_completion.py` that accidentally replaced `PowerShellComplete` while adding `NushellComplete` pre-Docker.
2. **Harbor Stale Trial `mtime` Bug & Cryptographic Provenance (`provenance.py`)**: Early multi-retry runs parsed old receipts before adding descending-mtime selection and cryptographic SHA-256 Merkle binding (`drydock verify-provenance`).
3. **1-Shot 20 KB Truncation Cliff vs. Multi-Turn Calibration**: Raising source excerpt budget from `20 KB` to `180 KB` and adding P2P-only iterative turns lifted `gemini-3.5-flash-lite` to **`50.0% pass@1` / `62.5% pass@5`** with zero hidden F2P leakage.
4. **Dual-Oracle Catching `abc.ABC` Overfitting (`D1`) & Missing Decorator Spec (`D5`)**: Remediated concrete `click.Constraint()` instantiation and `@group.command(section=...)` forwarding → **`8/8` Dual-Oracle PASS**.
5. **Wrong Twins Exposing Missing `NushellComplete.get_completions` Override & `@t.overload` (`D6`)**: Caught 2 surviving Wrong Twins (`REQ-05`/`REQ-07`) even at `100%` AST mutation, fixed both S1 & S2 plus ambiguous search-block matching in `wrong_twins.py` → **`64/64 (100.0%)` Wrong Twins**.
6. **In-Process UTF-8 Monkeypatch Killing Linux Locale Mutant (`D2`)**: Replaced Linux-equivalent `open(path)` survivor without `subprocess` (keeping security AST clean) → lifted `D2` raw AST mutation from `94.1%` to **`100.0%` (`17/17`)**.
7. **4-Artifact BenchGuard Catching Spec Typos (`D1`) & Tail-Buffer Edge Case (`D8`)**: Fixed `ParameterSource.ENVVAR → ENVIRONMENT` in `D1` `instruction.md` and `ScriptedBinaryStream.readline` trailing-bytes handling in `D8` `solution.patch`, raising `D8` AST mutation to **`95.0%`**.
8. **Windows Parallel `git worktree` `.git/config.lock` Contention**: Running 7 concurrent `LFWorktree` threads exposed `could not lock config file`; fixed cleanly with `_WORKTREE_LOCK` + retry backoff in `git_ops/worktree.py`.

---

## 6. Finalist Judge Q&A Playbook (With Cryptographic & Live Docker Receipts)

- **"Can an agent tamper with `/logs/verifier/reward.txt`, `/tmp` JSON, `.pyc` bytecode, or the canary?"**
  → Point to the 4-Barrier root supervisor (UID `1001` + private nonce-framed `os.pipe()` + pre-run `.pyc`/`.pth`/`conftest.py` purge + in-session randomized Process 2 canary), **`80/80` sabotage probes**, and our live Docker exploit receipts.
- **"How do you prove your evidence matches the exact shipped tasks after your last edit?"**
  → Run `drydock verify-provenance` → verifies SHA-256 Merkle root `56ce1626299874478698f0c5f599489372a82fc51d2688a04fa27214a4e78e30` against all 8 tasks, all `24/24` post-edit live Docker receipts (`canary_verified = true`), and all 7 global evidence bundles with **0 violations**.
- **"Isn't Gemini auditing Gemini biased?"**
  → Independent Cross-Family BenchGuard ran local open-weights **`ollama/qwen2.5-coder:3b`** (`$0.00`) vs. `gemini-3.5-flash-lite` across all 8 tasks → **`8/8` agreement ($\kappa = 1.000$, PABAK $= 1.000$, $\Delta\text{FPR} = 0.000$)** (`evidence/cross_family_audit.json`).
- **"Is the capability separation statistically real or small-sample noise?"**
  → `n = 5` trials × 8 tasks (`80/80` ATIF-v1.8 valid) yields **`+27.5 pp`** separation (`22.5% → 50.0%`), two-sided Fisher's exact **`p = 0.0193` (`p < 0.05`)**, unbiased hypergeometric `pass^k`, **`29/29` principled passes (`0` lucky)**, and **`8/8` monotonic 4PL-IRT**.
- **"Can Drydock generalize beyond Python and Click?"**
  → `examples/generalization_proof/` ships two live-Docker-certified Harbor `v0.25.0` packages generated via `ZodAdapter` (**TypeScript** `colinhacks/zod`, `nop=0.0`, `oracle=1.0`) and `JsonCppAdapter` (**C++17** `open-source-parsers/jsoncpp`, `nop=0.0`, `oracle=1.0`), while keeping `tasks/` **100% strictly single-repo `pallets/click 8.5.1`**.
