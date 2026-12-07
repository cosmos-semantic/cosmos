# Cosmos 1.6 P4.02 — OpenAI Codex Profile Certificate

**Task:** P4.02 — Build the Codex profile  
**Workstream:** Workstream 4 — External Harness Compatibility (Second Task)  
**Verdict:** COMPLETE (OpenAI Codex Profile Certificate)  
**Assurance Level:** Supported (`Supported` for `app_server` full lifecycle and `exec_json` reduced profile; strictly `Experimental` for `raw_interactive_cli`; `Unsupported` for unauthorized/denied routes)  
**Date:** 2026-09-05  

---

## Executive Summary

Task P4.02 establishes the **OpenAI Codex harness profile** (`@cosmos-ai/harness-codex@0.1.0`) governed by `spec/execution-stack/HARNESS-CONTRACT.md` (`cosmos.harness/1`).

The profile delivers Cosmos context safely to Codex execution surfaces through managed memory doorways (`CODEX.md`) and structured `turn/start.input` event payloads while strictly upholding:
1. **Cross-Harness Continuation (Core Verification Gate):** A task started in an external harness (e.g. Claude Code or DeepSeek Reference Kernel) can be resumed and continued in Codex without manual context reconstruction.
2. **Distinct Surface Support Verdicts:** Distinct verdicts across execution surfaces:
   - `app_server`: **`Supported`** (full lifecycle RPC over stdio/IPC, thread management, turn/start, item notifications).
   - `exec_json`: **`Supported`** (reduced profile, non-interactive `codex exec --json` streaming JSONL events).
   - `raw_interactive_cli`: **`Experimental`** (unstructured terminal session; cannot guarantee effect interception or structured lifecycle).
   - Policy-denied/unauthorized route: **`Unsupported`**.
3. **HC-009 Auto-Loaded Memory Disclosure:** All auto-loaded memory files (`CODEX.md`) are explicitly declared in the harness descriptor and context delivery artifacts.
4. **HC-010 & MG-N08 Secret Isolation:** Zero API keys (`OPENAI_API_KEY`), virtual tokens, or bearer headers appear in context files, doorways, descriptors, or receipts.
5. **HC-078 & HC-079 Non-Authoritative Boundary:** The harness status (`succeeded`) is treated as an unverified external claim. Task completion requires independent Cosmos evidence verification (`verified_complete: false` upon harness finish).

---

## Verification Gate Proof (per docs/versions/COSMOS-1.6.md:469)

> **Verification Gate:** A Task started in one harness can be continued in Codex without manual context reconstruction.

### Mathematical & State Formulation

Let $T$ be an active Cosmos Task with capability envelope digest $E$, session ref $S$, and target files $F$.  
Suppose $T$ executes turns $1 \dots N$ in Predecessor Harness $H_{\text{pred}} \in \{\text{Claude Code}, \text{DeepSeek Reference Kernel}\}$, producing completed effects $\{e_1, \dots, e_k\}$.

When continuing $T$ in Codex Harness $H_{\text{codex}}$:
1. **Monotonic Sequence Continuity:**
   $$\text{TurnNumber}(H_{\text{codex}}) = N + 1 > \text{TurnNumber}(H_{\text{pred}})$$
2. **Identity & Lineage Preservation:**
   $$\text{session\_ref}(H_{\text{codex}}) = \text{session\_ref}(H_{\text{pred}}) = S$$
   $$\text{envelope\_digest}(H_{\text{codex}}) = \text{envelope\_digest}(H_{\text{pred}}) = E$$
   $$\text{lineage\_pointer} = (H_{\text{pred}}, S, \text{episode\_ref}_{\text{pred}}, N)$$
3. **Automatic Context Projection:**  
   The Codex doorway (`CODEX.md`) and turn start input automatically synthesize:
   - Predecessor harness identifier and episode reference;
   - All completed predecessor effects $\{e_1, \dots, e_k\}$;
   - Uncompleted remaining task objectives and constraints;  
   **requiring zero manual context copy-paste or human memory reconstruction.**

### Empirical Continuation Verification Matrix

| Predecessor Harness ($H_{\text{pred}}$) | Predecessor Turn ($N$) | Resuming Harness ($H_{\text{codex}}$) | Resuming Turn ($N+1$) | Lineage Intact | Context Automatic | Test Reference |
|---|---|---|---|---|---|---|
| **`@cosmos-ai/harness-claude-code@0.1.0`** | Turn 3 | `@cosmos-ai/harness-codex@0.1.0` | **Turn 4** | **Verified** | **Automatic** (`CODEX.md` + prompt) | `integrations/harnesses/codex/tests/continuation.spec.ts`<br>`tests/cosmos16/test_codex_harness_profile.py` |
| **`@cosmos-ai/harness-deepseek@0.1.0`** | Turn 7 | `@cosmos-ai/harness-codex@0.1.0` | **Turn 8** | **Verified** | **Automatic** (`CODEX.md` + prompt) | `integrations/harnesses/codex/tests/continuation.spec.ts`<br>`tests/cosmos16/test_codex_harness_profile.py` |

---

## Codex Surface Support Matrix

| Surface ID | Protocol & Transport | Profile Mode | Structured Events | Interception Guarantee | Support Verdict |
|---|---|---|---|---|---|
| **`app_server`** | Stdio / JSON-RPC / IPC | `full_lifecycle` | `turn/start`, `item/agentMessage`, `item/commandExecution`, `turn/end` | High (native lifecycle RPC) | **`Supported`** |
| **`exec_json`** | CLI subprocess with `--json` | `reduced_profile` | JSONL streaming item events | High (deterministic JSON stream) | **`Supported`** |
| **`raw_interactive_cli`** | PTY / Interactive Terminal | `terminal_only` | Unstructured ANSI stdout | Low (fragile terminal scrape) | **`Experimental`** |
| **Unauthorized Route** | Any | None | N/A | None | **`Unsupported`** |

---

## Architectural Guarantees & Invariants

### 1. Managed Context Delivery & Memory Doorways (HC-009)
The profile projects Cosmos state into Codex's workspace memory architecture via `CODEX.md`:
- Delimited with standard Cosmos doorway markers:
  ```markdown
  <!-- COSMOS-CODEX-DOOR:START -->
  # Cosmos World & Task Context (Codex Doorway)
  ...
  <!-- COSMOS-CODEX-DOOR:END -->
  ```
- Transparently discloses auto-loaded memory files (`disclosed_memory_files: ["CODEX.md"]`).
- Projects task objective, capability envelope digest, file boundaries, and cross-harness continuation history.

### 2. Absolute Secret Isolation (HC-010 & MG-N08)
Zero secrets are permitted in harness memory files, descriptors, receipts, or prompt projections:
$$\text{Scan}(\text{CODEX.md} \cup \text{Descriptor} \cup \text{Receipt}, \{\text{"sk-proj-"}, \text{"OPENAI\_API\_KEY"}, \text{"Bearer "}, \dots\}) = \emptyset$$
Runtime validation (`assertNoSecretsInText`) actively rejects any context containing secret tokens before emitting files or receipts.

### 3. Non-Authoritative Boundary (HC-078 & HC-079)
When Codex completes a session and reports success:
- `receipt.status` is `succeeded`, but `receipt.verified_complete` is strictly initialized to `false`.
- Cosmos evidence policies (`Effect Broker` and verifiers) independently assess task completion.
- A harness claiming completion has zero authority to transition a Cosmos Task to `completed`.

---

## Conformance Fixtures

Empirical fixtures generated in `fixtures/execution-stack/harnesses/codex/`:
- `codex-app-server-supported.json`: Full app server surface with JSON-RPC lifecycle.
- `codex-exec-json-supported.json`: Non-interactive CLI streaming JSONL events.
- `codex-cross-harness-continuation.json`: Continuation from Claude Code Turn 3 to Codex Turn 4.
- `codex-unsupported-route.json`: Policy-denied route rejected as `Unsupported`.

---

## Verification Matrix & Test Evidence

1. **Codex Vitest Suite (`@cosmos-ai/harness-codex`):**
   - Command: `npx vitest run integrations/harnesses/codex`
   - Result: **4 test files, 14 passed, 0 failed** (verdict, context-delivery, continuation, profile).
2. **Codex TypeScript Typechecking:**
   - Command: `node C:\Temp\cosmos-dsh-clean-d347e703\node_modules\typescript\bin\tsc --noEmit -p integrations/harnesses/codex/tsconfig.json`
   - Result: **0 errors**.
3. **Full Vitest Across Integrations:**
   - Command: `npx vitest run integrations`
   - Result: **25 test files passed, 163 passed, 4 skipped (live tests), 0 failed**.
4. **Python Conformance Suite (`tests/cosmos16/test_codex_harness_profile.py`):**
   - Command: `python -m pytest tests/cosmos16/test_codex_harness_profile.py -v`
   - Result: **7 passed, 0 failed in 0.39s**.
5. **Full Python Regression Suite (`tests/cosmos16`):**
   - Command: `python -m pytest tests/cosmos16`
   - Result: **174 passed, 0 failed in 57.10s** (zero regressions across all Phase 0-4 suites).
6. **Execution Stack Conformance & Model Route Receipt Validation:**
   - Command: `python tools/run_execution_stack_conformance.py`
   - Result: **PASS: 4 conformance cases matched expectations (1 positive, 3 negative)**.
   - Command: `python -m pytest tests/cosmos16/test_model_gateway_contract.py`
   - Result: **8 passed (receipt validator: 4 valid accepted, 9 invalid rejected)**.
7. **Upstream Reference Cleanliness:**
   - Command: `git -C C:\Temp\cosmos-dsh-clean-d347e703 status`
   - Result: **clean, untouched (HEAD detached at d347e70)**.

---

## Artifact SHA256 Hashes

| File | SHA256 Hash |
|---|---|
| `integrations/harnesses/codex/package.json` | `sha256:cbe66952836810432f63abcaa9a8d9412a6c30785a231b482275822b06bf98b5` |
| `integrations/harnesses/codex/tsconfig.json` | `sha256:e951ca8164dc3fa7b8429ef7cae9d4919af60a1971f8f33dfcae248591929a69` |
| `integrations/harnesses/codex/src/env.d.ts` | `sha256:1251c9a21420d071d294718004ceeecb2748015a901a136e025e8a13b1e1de65` |
| `integrations/harnesses/codex/src/types.ts` | `sha256:905f90ebdc10a59187c21f194dc5c08ad0b97f8155fc811ba6275ce8503fe93d` |
| `integrations/harnesses/codex/src/verdict.ts` | `sha256:2e9135f2facab3132a7975215dbca7a7aeb48af08f7b400d6663b8ffb5403ce6` |
| `integrations/harnesses/codex/src/context-delivery.ts` | `sha256:3299a985dd9416c35b5e0fa65277f1cda11ed3ce15a088c1ca984309479a20c3` |
| `integrations/harnesses/codex/src/profile.ts` | `sha256:85b328368dd24e1d428634a4dfe1ed105f048defa52dc4b67322796020803b74` |
| `integrations/harnesses/codex/src/index.ts` | `sha256:ab813836f23c1061a168286c836980c2c4f905d444df3816a7073d918e791fb2` |
| `integrations/harnesses/codex/tests/verdict.spec.ts` | `sha256:615470717cad2426a72db9275420e5b850fd3d642d2c60e6e18fb021959622a8` |
| `integrations/harnesses/codex/tests/context-delivery.spec.ts` | `sha256:0366b22c77d29b31baf69728d80e403fe15b4d6b30930d70c06c1ba862e923bb` |
| `integrations/harnesses/codex/tests/continuation.spec.ts` | `sha256:09964cc3fe640dc43cd9a8202a2fda9a7e3a7dfe55a8fa194f569e54cdd560d3` |
| `integrations/harnesses/codex/tests/profile.spec.ts` | `sha256:da80e8455edc3e7d11679e066dc554c4c6eaa61eab4625fe9cb5518e3a6a195f` |
| `integrations/harnesses/codex/scripts/generate_profile_fixtures.ts` | `sha256:e46e8939b9753be9637b6d1d1835c5328836355090205a699fb36d7252257ce0` |
| `fixtures/execution-stack/harnesses/codex/codex-app-server-supported.json` | `sha256:a57ab56ebd638ccd284ec00b9c58418230954fb3ca7e7363f6f7a81a449832a1` |
| `fixtures/execution-stack/harnesses/codex/codex-cross-harness-continuation.json` | `sha256:b588bc4c0bbebee398a6ec74046752a6fa821919130f8481059fff2661e20ad1` |
| `fixtures/execution-stack/harnesses/codex/codex-exec-json-supported.json` | `sha256:2c72c01fdfb204b56e95708b8459dcc4fd73094826bfea8c0797598ecf93dd10` |
| `fixtures/execution-stack/harnesses/codex/codex-unsupported-route.json` | `sha256:00910104fc5f4a28e90d9852852d68cd2ff7dd9f701d55a2fd0139ec31544a75` |
| `tests/cosmos16/test_codex_harness_profile.py` | `sha256:12f779e77d80fa49b6ea1500f94ee6c72acfa01d4183fad2ad12662a4c07dc31` |
