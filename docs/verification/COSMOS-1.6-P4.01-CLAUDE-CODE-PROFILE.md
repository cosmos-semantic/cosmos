# Cosmos 1.6 P4.01 — Claude Code and Free Claude Code Profile Certificate

**Task:** P4.01 — Build the Claude Code / Free Claude Code profile  
**Workstream:** Workstream 4 — External Harness Compatibility (First Task)  
**Verdict:** COMPLETE (Claude Code and Free Claude Code Profile Certificate)  
**Assurance Level:** Experimental (`Supported` for native Anthropic and supported gateway-to-Claude; strictly `Experimental` for Free Claude Code non-Claude proxies)  
**Date:** 2026-09-05  

---

## Executive Summary

Task P4.01 establishes the **Claude Code / Free Claude Code harness profile** (`@cosmos-ai/harness-claude-code@0.1.0`) governed by `spec/execution-stack/HARNESS-CONTRACT.md` (`cosmos.harness/1`).

The profile delivers Cosmos context safely to Claude Code through managed memory doorways (`CLAUDE.local.md`) and headless CLI prompt projections while strictly upholding:
1. **Distinct Support Verdicts:** Native direct Claude (`Supported`), supported gateway-to-Claude (`Supported`), Free Claude Code proxy with non-Claude models (strictly `Experimental`), and policy-denied routes (`Unsupported`).
2. **Honest Labeling Guarantee:** Free Claude Code proxying to non-Claude models (e.g. DeepSeek, local models) is forbidden from claiming `Supported` or `Certified` status due to heuristic tool calling translation, regex parsing, and schema divergence.
3. **HC-009 Auto-Loaded Memory Disclosure:** All auto-loaded memory and configuration files are explicitly declared in the harness descriptor and context delivery artifacts.
4. **HC-010 & MG-N08 Secret Isolation:** Zero API keys (`ANTHROPIC_API_KEY`, `OPENROUTER_API_KEY`), virtual tokens, or bearer headers appear in context files, descriptors, or start receipts.
5. **HC-078 & HC-079 Non-Authoritative Boundary:** The harness status (`succeeded`) is treated as an unverified external claim. Task completion requires independent Cosmos evidence verification.

---

## Verification Gate Proof (per docs/versions/COSMOS-1.6.md:468)

> **Verification Gate:** Direct Claude, supported gateway-to-Claude, and experimental gateway-to-non-Claude cases have distinct support verdicts.

| Route Candidate | Model & Provider | Endpoint Class | Route Category | Support Verdict | Heuristic Translation | Test Reference |
|---|---|---|---|---|---|---|
| **Direct Claude** | `claude-3-7-sonnet`<br>`provider:anthropic` | `direct` | `direct_claude` | **`Supported`** | `false` | `tests/cosmos16/test_claude_code_harness_profile.py::test_distinct_support_verdicts`<br>`integrations/harnesses/claude-code/tests/verdict.spec.ts` |
| **Supported Gateway-to-Claude** | `anthropic/claude-3.7-sonnet`<br>`gateway:openrouter` | `hosted_gateway` | `supported_gateway_to_claude` | **`Supported`** | `false` | `tests/cosmos16/test_claude_code_harness_profile.py::test_distinct_support_verdicts`<br>`integrations/harnesses/claude-code/tests/verdict.spec.ts` |
| **Experimental Gateway-to-Non-Claude** | `deepseek-chat`<br>`gateway:free-claude-code` | `hosted_gateway` | `experimental_gateway_to_non_claude` | **`Experimental`** | `true` | `tests/cosmos16/test_claude_code_harness_profile.py::test_honest_labeling_invariant_free_claude_code`<br>`integrations/harnesses/claude-code/tests/verdict.spec.ts` |
| **Unsupported / Policy-Denied** | `unauthorized-model`<br>`provider:unknown` | `direct` | `unsupported_route` | **`Unsupported`** | `false` | `tests/cosmos16/test_claude_code_harness_profile.py::test_distinct_support_verdicts`<br>`integrations/harnesses/claude-code/tests/verdict.spec.ts` |

---

## Architectural Guarantees & Invariants

### 1. Honest Compatibility Labeling Invariant
When Claude Code is run against non-Claude models through proxies such as Free Claude Code, the harness relies on heuristic prompt formatting, regex-based tool call extraction, and lossy JSON Schema translations.
Under Cosmos governance:
$$\text{isFreeClaudeCode}(\text{route}) \lor \neg\text{isClaudeModel}(\text{model\_id}) \implies \text{verdict} = \text{Experimental}$$
The profile enforces that such routes:
- **Cannot claim** `Supported` or `Certified`;
- **Explicitly declare known limitations** in `descriptor.known_limitations` (regex parsing fragility, tool schema divergence, lossy parameter mapping);
- **Flag `heuristicTranslation = true`** in verdict evaluations.

### 2. Managed Context Delivery & Memory Doorways (HC-009)
The profile projects Cosmos state into Claude Code's native memory architecture via `CLAUDE.local.md`:
- Delimited with standard Cosmos doorway markers:
  ```markdown
  <!-- COSMOS-CLAUDE-DOOR:START -->
  # Cosmos World & Task Context (Claude Code Doorway)
  ...
  <!-- COSMOS-CLAUDE-DOOR:END -->
  ```
- Transparently discloses auto-loaded memory files (`disclosed_memory_files: ["CLAUDE.local.md"]`).
- In headless CLI invocations, projects objective, constraints, and envelope boundaries without polluting chat history.

### 3. Absolute Secret Isolation (HC-010 & MG-N08)
Zero secrets are permitted in harness memory files, descriptors, receipts, or prompt projections:
$$\text{Scan}(\text{CLAUDE.local.md} \cup \text{Descriptor} \cup \text{Receipt}, \{\text{"sk-ant-"}, \text{"ANTHROPIC\_API\_KEY"}, \dots\}) = \emptyset$$
Runtime validation (`assertNoSecretsInText`) actively rejects any context containing secret tokens before writing to disk.

### 4. Non-Authoritative Boundary (HC-078 & HC-079)
Even when Claude Code exits with status code 0 and reports task success:
- `receipt.verified_complete` remains `false`.
- Cosmos evidence policies (`Effect Broker` and verifiers) independently assess task completion.
- A harness claiming completion has zero authority to transition a Cosmos Task to `completed`.

---

## Conformance Fixtures

Empirical fixtures generated in `fixtures/execution-stack/harnesses/claude-code/`:
- `direct-claude-supported.json`: Direct Claude route with Anthropic provider.
- `gateway-claude-supported.json`: OpenRouter gateway route with Claude 3.7 Sonnet.
- `free-claude-code-experimental.json`: Free Claude Code proxy with DeepSeek Chat (strictly `Experimental`).
- `unsupported-route-denied.json`: Unauthorized model route rejected as `Unsupported`.

---

## Verification Matrix & Test Evidence

1. **Claude Code Vitest Suite (`@cosmos-ai/harness-claude-code`):**
   - Command: `node C:\Temp\cosmos-dsh-clean-d347e703\node_modules\vitest\vitest.mjs run integrations/harnesses/claude-code`
   - Result: **3 test files, 14 passed, 0 failed** (verdict, context-delivery, profile).
2. **Claude Code TypeScript Typechecking:**
   - Command: `node C:\Temp\cosmos-dsh-clean-d347e703\node_modules\typescript\bin\tsc --noEmit -p integrations/harnesses/claude-code/tsconfig.json`
   - Result: **0 errors**.
3. **Full Vitest Across Integrations:**
   - Command: `node C:\Temp\cosmos-dsh-clean-d347e703\node_modules\vitest\vitest.mjs run integrations/model-gateways integrations/harnesses`
   - Result: **21 test files passed, 149 passed, 4 skipped (live tests), 0 failed**.
4. **Python Conformance Suite (`tests/cosmos16/test_claude_code_harness_profile.py`):**
   - Command: `python -m pytest tests/cosmos16/test_claude_code_harness_profile.py -v`
   - Result: **8 passed, 0 failed in 0.31s**.
5. **Full Python Regression Suite (`tests/cosmos16`):**
   - Command: `python -m pytest tests/cosmos16 -v`
   - Result: **159 passed, 242 subtests passed, 0 failed in 65.78s** (zero regressions across all Phase 0-4 suites).
6. **Execution Stack Conformance & Model Route Receipt Validation:**
   - `python tools/validate_model_route_receipts.py` -> **PASS: 4 valid accepted, 9 invalid rejected**.
   - `python tools/run_execution_stack_conformance.py` -> **PASS: 4 conformance cases matched**.
7. **Clean Upstream Checkout:**
   - `git -C C:\Temp\cosmos-dsh-clean-d347e703 status` -> **HEAD detached at d347e70, nothing to commit, working tree clean**.

---

## Artifact Digests

| Artifact | SHA256 Digest |
|---|---|
| `integrations/harnesses/claude-code/package.json` | `sha256:4d7a802fc087c49a1333d529ae2a3caaa0e1669722c864b3a37a59995af98238` |
| `integrations/harnesses/claude-code/tsconfig.json` | `sha256:7c5ba65507be457a4e69b59ca54eb9ea67e3bfce9df8cb7bb2dd98bb03b41d34` |
| `integrations/harnesses/claude-code/src/types.ts` | `sha256:92330a10996c561722d56a297906d0c6ca785e05417ae41180376d4957eeb789` |
| `integrations/harnesses/claude-code/src/verdict.ts` | `sha256:2d1bf21d4285dd689c565f49c5e50529f799745dc7169bb8e3fca414b986c757` |
| `integrations/harnesses/claude-code/src/context-delivery.ts` | `sha256:d814be0e4e5db8dbe559ca5fa2dbf88360d8438186178c1873ea614275f2c41c` |
| `integrations/harnesses/claude-code/src/profile.ts` | `sha256:c9ec8d7fe6eb2690962ff3c43425cb06ec1fe0c7490fe7f20fb2478e5c8db993` |
| `integrations/harnesses/claude-code/src/index.ts` | `sha256:d6b677a2fb0e85fc568478440fbdd36506f375086a9f53e218206dca50785125` |
| `integrations/harnesses/claude-code/tests/verdict.spec.ts` | `sha256:3266eb273dbd6a7ef64096feec9580b06a0149021e1d701df18f7db0ba2eb51a` |
| `integrations/harnesses/claude-code/tests/context-delivery.spec.ts` | `sha256:e0b57e7ebec18165cf443204e38e46dd704439c766b15ecb477cb54cbfb27218` |
| `integrations/harnesses/claude-code/tests/profile.spec.ts` | `sha256:8894ce518041a34bb945d81b3ddfcb56f8f55ba6a3ae2161b96d9cc938a9e71b` |
| `integrations/harnesses/claude-code/scripts/generate_profile_fixtures.ts` | `sha256:9ba670d8a520d2d385f0962a937a0e363673f848ce1fa44f3ae5d8525b34ddb4` |
| `fixtures/execution-stack/harnesses/claude-code/direct-claude-supported.json` | `sha256:73fc0be306fb853e275f6bc303b7a544c7dd884ec810058b73053ff8e91987d6` |
| `fixtures/execution-stack/harnesses/claude-code/gateway-claude-supported.json` | `sha256:cfa8072049615a1e2714c62c3e414c3fc2bb57a95b0583b48f654b0bf5a2f588` |
| `fixtures/execution-stack/harnesses/claude-code/free-claude-code-experimental.json` | `sha256:69b07119ff3be3ba73e5bf0d421fb22467d3c010d297cb73f1d84a7e937d1e08` |
| `fixtures/execution-stack/harnesses/claude-code/unsupported-route-denied.json` | `sha256:802951bc444766bf74da8d689fb896f5bda5ee63aaee81b2bfabf0004ffca474` |
| `tests/cosmos16/test_claude_code_harness_profile.py` | `sha256:91605ceae392bb071850fc497ef058145fbeae242637207c8ca735e5d3fc3c03` |

---

## Conclusion & Next Task

Task P4.01 is fully certified.

**Current next Task:** `P4.02` — Build the Codex profile (`@cosmos-ai/harness-codex`).

<!-- cosmos:historical: dated 1.6 verification record; its "Current next Task" line is historical and no longer declares current work (Assurance Kernel program W1a.01c, 2026-09-17) -->
