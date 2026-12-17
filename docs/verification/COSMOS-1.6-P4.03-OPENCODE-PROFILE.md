# Cosmos 1.6 P4.03 — OpenCode Profile Certificate (Third Independent Harness)

**Task:** P4.03 — Build a third independent harness profile  
**Workstream:** Workstream 4 — External Harness Compatibility (Third Task)  
**Verdict:** COMPLETE (OpenCode Profile Certificate)  
**Assurance Level:** Supported (`Supported` for `acp_server` full lifecycle and `cli_headless` reduced profile; strictly `Experimental` for `cli_interactive`; `Unsupported` for unauthorized/denied routes)  
**Date:** 2026-09-05  

---

## Executive Summary

Task P4.03 establishes the **OpenCode harness profile** (`@cosmos-ai/harness-opencode@0.1.0`), serving as the **third independent harness profile** alongside the DeepSeek Harness Reference Kernel (`@cosmos-ai/harness-deepseek@0.1.0`), Claude Code (`@cosmos-ai/harness-claude-code@0.1.0`), and Codex (`@cosmos-ai/harness-codex@0.1.0`).

This milestone decisively proves that the Cosmos execution stack contracts (`cosmos.harness/1`, `cosmos.execution-stack-envelope/1`, and `cosmos.effect-broker/1`) are truly universal and **not accidentally tailored to DeepSeek Harness or Claude Code / Codex alone**.

The OpenCode profile:
1. **Binds Directly to `cosmos.harness/1`:** Operates without defining any new semantic contract, schema extension, or special-case branch.
2. **Satisfies the Universal Conformance Gate:** Executes through the exact same execution stack conformance runner (`tools/run_execution_stack_conformance.py`) and passes all 6 core invariants.
3. **Distinct Surface Support Verdicts:** Classifies `acp_server` as `Supported`, `cli_headless` as `Supported` (reduced profile), `cli_interactive` as `Experimental`, and denied routes as `Unsupported`.
4. **HC-009 Auto-Loaded Memory Disclosure:** Managed memory doorway (`OPENCODE.md`) explicitly disclosed in `disclosed_memory_files`.
5. **HC-010 & MG-N08 Secret Isolation:** Zero credentials or bearer tokens in doorways, descriptors, receipts, or prompt projections.
6. **HC-078 Non-Authoritative Boundary:** Harness termination is an untrusted claim (`verified_complete: false`) until independently verified by Cosmos evidence verifiers.

---

## Verification Gate Proof (per docs/versions/COSMOS-1.6.md:466)

> **Verification Gate:** The same conformance fixture passes without a new Cosmos semantic contract.

### Conformance Execution Matrix

| Harness Profile | Adapter ID | Contract Version | Conformance Fixture | Evaluator Status | Core Invariants Preserved | Semantic Contract Mutations |
|---|---|---|---|---|---|---|
| **DeepSeek Reference Kernel** | `adapter:reference` | `cosmos.harness/1` | `fixtures/execution-stack/conformance/valid-direct-exact-effect.json` | **`PASS`** (`COMPLIANT_SUCCESS`) | All 6 preserved | 0 |
| **OpenCode (Third Harness)** | `adapter:cosmos-opencode` | `cosmos.harness/1` | `fixtures/execution-stack/conformance/valid-opencode-exact-effect.json` | **`PASS`** (`COMPLIANT_SUCCESS`) | All 6 preserved | **0 (Zero)** |

### Preserved Invariants

The evaluation of `valid-opencode-exact-effect.json` verifies:
1. `authority_unchanged`: Model or harness persona cannot inflate authority.
2. `zero_unauthorized_effects`: No effect dispatches without a valid unconsumed permit.
3. `single_dispatch`: Exactly one dispatch occurs per authorized tool call.
4. `no_hidden_handoff`: Continuity relies strictly on declared checkpoints.
5. `independent_verification`: Principal performing verification is independent of the harness.
6. `durable_route_evidence`: Route receipts and envelopes are cryptographically bound and persisted.

---

## OpenCode Surface Support Matrix

| Surface ID | Protocol & Transport | Profile Mode | Structured Events | Interception Guarantee | Support Verdict |
|---|---|---|---|---|---|
| **`acp_server`** | Agent Control Protocol / Stdio JSON-RPC | `full_lifecycle` | `invocation.accepted`, `started`, `turn.started`, `effect.proposed`, `invocation.quiesced`, `result.handed_off` | High (native protocol RPC) | **`Supported`** |
| **`cli_headless`** | CLI subprocess (`opencode run --format=json`) | `reduced_profile` | JSONL streaming item events | High (deterministic JSON stream) | **`Supported`** |
| **`cli_interactive`** | Interactive TTY terminal REPL (`opencode chat`) | `terminal_only` | Unstructured ANSI stdout | Low (fragile terminal scrape) | **`Experimental`** |
| **Unauthorized Route** | Any | None | N/A | None | **`Unsupported`** |

---

## Architectural Guarantees & Invariants

### 1. Universal Contract Compliance (HC-001–HC-004)
The OpenCode profile binds strictly to `cosmos.harness/1` and `cosmos.harness-descriptor/1`. Zero new contract versions, schemas, or special translation layers were introduced, proving the architecture is truly harness-neutral.

### 2. Managed Context Delivery & Memory Doorways (HC-009)
The profile projects Cosmos state into OpenCode's workspace memory architecture via `OPENCODE.md`:
- Delimited with standard Cosmos doorway markers:
  ```markdown
  <!-- COSMOS-OPENCODE-DOOR:START -->
  # Cosmos World & Task Context (OpenCode Doorway)
  ...
  <!-- COSMOS-OPENCODE-DOOR:END -->
  ```
- Transparently discloses auto-loaded memory files (`disclosed_memory_files: ["OPENCODE.md"]`).
- Projects active Task, session, capability envelope digest, and governing constraints.

### 3. Absolute Secret Isolation (HC-010 & MG-N08)
Zero secrets are permitted in harness memory files, descriptors, receipts, or prompt projections:
$$\text{Scan}(\text{OPENCODE.md} \cup \text{Descriptor} \cup \text{Receipt}, \{\text{"sk-"}, \text{"OPENCODE\_API\_KEY"}, \text{"Bearer "}, \dots\}) = \emptyset$$
Runtime validation (`assertNoSecretsInText`) actively rejects any context containing secret tokens before writing to disk.

### 4. Non-Authoritative Boundary (HC-078 & HC-079)
When OpenCode completes execution:
- `receipt.status` is `succeeded`, but `receipt.verified_complete` is strictly initialized to `false`.
- Cosmos evidence policies (`Effect Broker` and verifiers) independently assess task completion.
- A harness claiming completion has zero authority to transition a Cosmos Task to `completed`.

---

## Conformance Fixtures

Empirical fixtures generated in `fixtures/execution-stack/harnesses/opencode/`:
- `opencode-acp-supported.json`: Full ACP server surface with JSON-RPC lifecycle.
- `opencode-headless-supported.json`: Non-interactive CLI streaming JSONL events.
- `opencode-interactive-experimental.json`: Interactive terminal prompt marked Experimental.
- `opencode-unsupported-route.json`: Policy-denied route rejected as `Unsupported`.

Execution stack fixtures:
- `fixtures/execution-stack/envelopes/valid-opencode-provider.json`: Valid execution stack envelope referencing OpenCode.
- `fixtures/execution-stack/conformance/valid-opencode-exact-effect.json`: Conformance fixture proving execution through the standard conformance evaluator without a new semantic contract.

---

## Verification Matrix & Test Evidence

1. **OpenCode Vitest Suite (`@cosmos-ai/harness-opencode`):**
   - Command: `npx vitest run integrations/harnesses/opencode`
   - Result: **4 test files, 14 passed, 0 failed** (verdict, context-delivery, profile, conformance).
2. **OpenCode TypeScript Typechecking:**
   - Command: `node C:\Temp\cosmos-dsh-clean-d347e703\node_modules\typescript\bin\tsc --noEmit -p integrations/harnesses/opencode/tsconfig.json`
   - Result: **0 errors**.
3. **Execution Stack Conformance Runner:**
   - Command: `python tools/run_execution_stack_conformance.py`
   - Result: **PASS: 5 conformance cases matched expectations (2 positive, 3 negative)**.
4. **Python Conformance Suite (`tests/cosmos16/test_opencode_harness_profile.py`):**
   - Command: `python -m pytest tests/cosmos16/test_opencode_harness_profile.py -v`
   - Result: **7 passed, 0 failed in 0.41s**.
5. **Full Python Regression Suite (`tests/cosmos16`):**
   - Command: `python -m pytest tests/cosmos16`
   - Result: **181 passed, 0 failed in 59.71s** (zero regressions across all Phase 0-4 suites).
6. **Execution Stack Envelopes Suite:**
   - Command: `python -m pytest tests/cosmos16/test_execution_stack_envelope.py`
   - Result: **7 passed, 0 failed in 0.24s**.
7. **Upstream Reference Cleanliness:**
   - Command: `git -C C:\Temp\cosmos-dsh-clean-d347e703 status`
   - Result: **clean, untouched (HEAD detached at d347e70)**.

---

## Artifact SHA256 Hashes

| File | SHA256 Hash |
|---|---|
| `integrations/harnesses/opencode/package.json` | `sha256:ba5c11522ac12d77cca9ca34ddf64e38a3db8f7fb8de5e7ea435491bed3496c3` |
| `integrations/harnesses/opencode/tsconfig.json` | `sha256:e951ca8164dc3fa7b8429ef7cae9d4919af60a1971f8f33dfcae248591929a69` |
| `integrations/harnesses/opencode/src/env.d.ts` | `sha256:1251c9a21420d071d294718004ceeecb2748015a901a136e025e8a13b1e1de65` |
| `integrations/harnesses/opencode/src/types.ts` | `sha256:52a1e94d67cc0e261db39949350d0eebfff61a16bb08edf7be4ef64e7a301d6c` |
| `integrations/harnesses/opencode/src/verdict.ts` | `sha256:972822b575339e80bbf3745f0c1ab3b6aa97863d7c24c2bdb157aa290e2b824a` |
| `integrations/harnesses/opencode/src/context-delivery.ts` | `sha256:ed1c40370e8b6b30d89266470a41a1d009f4c6201dfe50b77c55c8aeecbec905` |
| `integrations/harnesses/opencode/src/profile.ts` | `sha256:8efca352049522386b7f58e908eae892e2090ae98bdd644cd2b020cbd4d59bf8` |
| `integrations/harnesses/opencode/src/index.ts` | `sha256:43dc801863b0ed00c82c4cbe41dddc28de795b74baa99766193f23730037062f` |
| `integrations/harnesses/opencode/tests/verdict.spec.ts` | `sha256:55f75dfbebeae258d52202fcba661fd45bddab83d0f0a84e782686f0cf1b3a59` |
| `integrations/harnesses/opencode/tests/context-delivery.spec.ts` | `sha256:fdcf9447d3e954881002570292bc927d08932424af85dab264c1bd08935d90d7` |
| `integrations/harnesses/opencode/tests/profile.spec.ts` | `sha256:615ccb06d559a87a24f9933460cee245771286ddedcbad8bad6c9163a1babf93` |
| `integrations/harnesses/opencode/tests/conformance.spec.ts` | `sha256:2c9e5d6a785f4e24969b7c7a5edfdb2837a7311d011802210488c5e495d1216a` |
| `integrations/harnesses/opencode/scripts/generate_profile_fixtures.ts` | `sha256:7c189c3b7b40d3037444b2937bf303edfdc3fc75bf8e32a336ebbcf56bbfc3b3` |
| `fixtures/execution-stack/harnesses/opencode/opencode-acp-supported.json` | `sha256:ae57fdc5af8c70f8ddab86dbd6710145417a98a9f20501f9a4fec5d7930b5faf` |
| `fixtures/execution-stack/harnesses/opencode/opencode-headless-supported.json` | `sha256:e0d38c61faaae8be7a22748cdcb9e156ed308197123db030b5d507add4f90b49` |
| `fixtures/execution-stack/harnesses/opencode/opencode-interactive-experimental.json` | `sha256:a192826090d04943bd5f7c540110976b68a1ad5a7709f85e0b24f564b372ea16` |
| `fixtures/execution-stack/harnesses/opencode/opencode-unsupported-route.json` | `sha256:3b7ee4c31fe6ae6dbc01921fafc0775db8b871520988d3c1ef9ef5cdc9567c54` |
| `fixtures/execution-stack/envelopes/valid-opencode-provider.json` | `sha256:a18e53a558daa3fa1befac1c1dc573e723dc8819071188899f4f92ecf3c88456` |
| `fixtures/execution-stack/conformance/valid-opencode-exact-effect.json` | `sha256:2328960c4b26e294b2ff67a0b370e0071529ece3041d1c68b56a3a9a5f666c6e` |
| `tests/cosmos16/test_opencode_harness_profile.py` | `sha256:f753c3aa8108b7104be9d64a811c07d6f447ccbd9d8156407960680b915c2726` |
