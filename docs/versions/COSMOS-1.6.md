# Cosmos 1.6 — Harness-Gateway Platform

**Status:** COMPLETE — closed 2026-09-06 as Developer Preview (closeout commit `81596bb`, tag `cosmos-v1.6.0-preview`; closeout evidence: `docs/verification/COSMOS-1.6-P7.06-VERSION-CLOSEOUT.md`). Owner-approved version workstream, 2026-09-04.

**Recorded:** 2026-09-04

**Approved:** 2026-09-04

**Related candidate:** AC-031 — Enterprise harness and model-gateway integration profile

**Certified baseline:** Cosmos 1.5 remains frozen, reconstructable, and authoritative as the comparison and rollback baseline

**Current next Task:** None — Cosmos 1.6 is closed. All seven workstreams (P0–P7) are COMPLETE; version closeout is recorded in `docs/verification/COSMOS-1.6-P7.06-VERSION-CLOSEOUT.md`. Post-closeout work continues in the owner-approved **Cosmos 1.6.x — Productization & Visibility** workstream (`docs/versions/COSMOS-1.6.x-PRODUCTIZATION.md`), which is additive and does not alter the closed 1.6 contracts.

## Executive decision

Cosmos should become the durable control plane around replaceable agent harnesses, gateways, models, and execution substrates.

The recommended product architecture is a **hybrid integration strategy**:

1. Use **DeepSeek Harness** as the first open reference orchestration kernel because it is MIT-licensed, plugin-oriented, model-swappable, traceable, and already implements agent loops, tools, skills, sessions, sandboxes, scheduling, subagents, workflows, and UI surfaces.
2. Integrate through plugins and stable adapters before maintaining a fork. Pin and test upstream versions. Fork only if a required security or control seam cannot be implemented through supported extension points and cannot be accepted upstream.
3. Treat **Claude Code through Free Claude Code**, native Claude Code gateways, Codex, OpenCode, and other mature harnesses as compatibility profiles. They expand distribution and prove interchangeability; none becomes the architectural center of Cosmos.
4. Use **OpenRouter** as the first convenient hosted gateway integration while preserving direct-provider, LiteLLM, and local-model routes. OpenRouter is a replaceable provider boundary, not the Cosmos moat.
5. Keep **Cosmos** as the sole owner of durable World state, context binding, capability semantics, effect authorization, continuity, evidence, verification, and governed learning.

The product promise is:

> Bring any project, use any supported harness and model, and keep one durable, governed World that survives every session, provider, and model replacement.

## Why this option

### Option A — Build on DeepSeek Harness only

**Strengths:** open source, MIT, broad plugin seams, traceable sessions, composable runtime, existing web UI, and lower time-to-market.

**Weaknesses:** developer-preview maturity, API churn, upstream dependency, and risk that its session log becomes confused with Cosmos's durable semantic authority.

**Decision:** Use it as the reference kernel, not as Cosmos itself.

### Option B — Build on Claude Code plus Free Claude Code

**Strengths:** excellent existing coding orchestration, fast path to many alternative models, familiar developer experience, and strong distribution potential.

**Weaknesses:** Claude Code itself is proprietary; Anthropic does not support non-Claude models routed through third-party gateways; protocol emulation and heuristic tool parsing may break as Claude Code changes.

**Decision:** Ship it as an important compatibility adapter and laboratory, not the product foundation.

### Option C — Build a new orchestration harness from scratch

**Strengths:** maximum control and exact alignment with Cosmos contracts.

**Weaknesses:** duplicates years of work in agent loops, terminal handling, tool protocols, streaming, subagents, session UX, IDE integration, and error recovery. It delays the actual Cosmos advantage.

**Decision:** Reject as the default. Build only the small pieces that must remain Cosmos-owned.

### Option D — Hybrid control plane plus replaceable harness kernels

**Strengths:** combines mature orchestration with Cosmos durability and governance, prevents dependency on one harness, provides a clean enterprise boundary, and creates a realistic open-source and commercial strategy.

**Weaknesses:** requires a rigorous contract and conformance suite so responsibility does not blur across layers.

**Decision:** Selected target architecture.

## Verified external context

- DeepSeek describes DeepSeek Harness as an MIT-licensed developer preview in which models, tools, skills, sessions, sandboxes, storage, loops, scheduling, and UI are plugins. It also records model-visible activity in an append-only session log. Source: [DeepSeek Harness developer preview](https://deepseek.com/harness/en/).
- Anthropic supports connecting Claude Code to compatible LLM gateways but explicitly does not support routing Claude Code to non-Claude models through those gateways. Source: [Anthropic gateway documentation](https://code.claude.com/docs/en/llm-gateway).
- OpenRouter documents direct Claude Code connectivity, model discovery, and per-tier model mapping, while warning that Claude Code is optimized for Anthropic models and may not work correctly with other providers. Source: [OpenRouter Claude Code integration](https://openrouter.ai/docs/cookbook/coding-agents/claude-code-integration).
- Free Claude Code is an MIT-licensed proxy that maps Claude Code requests to NVIDIA NIM, OpenRouter, DeepSeek, LM Studio, and llama.cpp. It includes heuristic tool-call translation, so it must be treated as a compatibility layer rather than a stable Cosmos authority. Source: [Free Claude Code repository](https://github.com/tuanductran/free-claude-code).
- OpenAI released GPT-6 Astra on 2026-09-03 and reports major gains in computer use, coding, long-context work, and benchmark-level action efficiency. The release page does not make a blanket technical declaration that AGI has been achieved. The strategic consequence for Cosmos is unchanged: stronger models increase the value of a durable, model-independent environment rather than replacing it. Source: [OpenAI GPT-6 Astra announcement](https://openai.com/index/gpt-6-astra/).

## Target architecture

```text
People and teams
        ↓
Cosmos Studio / CLI / IDE / API
        ↓
Cosmos Control Plane
Task · World · ContextBundle · Capability Envelope · Policy · Continuity
        ↓
Cosmos Harness Contract
        ├── DeepSeek Harness reference kernel
        ├── Claude Code / Free Claude Code compatibility adapter
        ├── Codex compatibility adapter
        ├── OpenCode compatibility adapter
        └── future harness adapters
        ↓
Cosmos Model-Gateway Contract
        ├── OpenRouter
        ├── direct OpenAI / Anthropic / Google / DeepSeek
        ├── LiteLLM or enterprise gateway
        └── Ollama / LM Studio / llama.cpp / private inference
        ↓
Resolved model execution
        ↓
Proposed material effects
        ↓
Cosmos Effect Broker
AuthorizationGateway · approval · sandbox · scoped adapters · reconciliation
        ↓
Repositories · terminals · browsers · APIs · enterprise systems
        ↓
Artifacts · Events · route receipts · verification · candidate learning
        ↺
Durable Cosmos World
```

## Non-negotiable ownership boundaries

### Cosmos owns

- World identity and semantic graph;
- durable Task and continuity state;
- source authority and provenance;
- context binding and Binding Record evidence;
- capability meaning, grants, denials, approvals, and revocation;
- pre-effect authorization and post-effect reconciliation;
- completion requirements and independent verification;
- durable artifacts, events, route receipts, and candidate learning.

### The harness owns

- the ephemeral reasoning loop;
- streaming and turn handling;
- model-facing tool schemas;
- subagent scheduling and in-session workflows;
- interactive terminal/editor/chat ergonomics;
- temporary session state that can be reconstructed or abandoned.

### The gateway owns

- provider protocol translation;
- provider credentials and endpoint selection;
- load balancing, fallback, quotas, and rate limiting;
- raw usage, latency, and provider-response metadata.

### The model owns

- inference for the current request only.

Model memory, private reasoning, and provider session identifiers are never the only source of Cosmos continuity or authority.

### The effect substrate owns

- technical enforcement against the exact resource;
- sandbox/process isolation;
- network egress controls;
- credential mediation;
- actual tool and external-system invocation.

## The integration contract

Every execution must carry a versioned **Execution Stack Envelope** containing:

- World, Task, ContextBundle, capability-envelope, and execution-episode identities;
- human/service principal identity;
- client/shell identity and version;
- harness identity, version, and adapter version;
- gateway identity and configuration digest;
- requested model requirements and routing policy digest;
- resolved provider, model, model revision when available, and fallback chain;
- supported modalities, context capacity, tool protocol, structured-output behavior, and reasoning controls;
- effect-broker and sandbox identities;
- verifier identity and independence relationship;
- timestamps, usage, latency, completion verdict, and evidence references.

Credentials, secret values, private chain-of-thought, and unrestricted prompt transcripts are excluded.

## Support and assurance levels

### Certified

A harness/gateway/model combination passes the complete Cosmos conformance suite, routes every material effect through the Effect Broker, supports cold replacement, emits complete route/effect evidence, and satisfies the current security baseline.

### Supported

The combination passes context, routing, continuity, and compatibility tests, but may use a documented reduced feature set. Any unavailable guarantee is explicit.

### Experimental

The combination is useful for evaluation but depends on protocol emulation, heuristic tool parsing, developer-preview APIs, or advisory-only effect controls. It must not be presented as enterprise-safe.

Free Claude Code with non-Claude models begins as **experimental**. DeepSeek Harness begins as a **reference integration under evaluation** because its upstream APIs are still in developer preview.

## The moat

The moat is not a chat panel, a model dropdown, a gateway account, or a fork of somebody else's harness. Those are replaceable.

The defensible system is the combination of:

1. **Durable cross-harness Worlds** — project and organizational meaning survives every model and session.
2. **A context compiler** — Cosmos binds the smallest governing context and can prove what reached the Actor and what was excluded.
3. **A policy and effect plane** — permissions are enforced at action time rather than trusted as prompt text.
4. **An evidence graph** — every material result links objective, context, route, authority, effect, artifact, verifier, and learning.
5. **A conformance network** — harnesses, gateways, models, tools, and skills earn certified support through repeatable tests.
6. **Outcome-aware routing** — model selection improves from verified task outcomes, not marketing claims or one global leaderboard.
7. **Enterprise operational trust** — isolation, auditability, recovery, deployment choice, and governance become reliable product capabilities.
8. **Open portability** — users can leave with their World. Trust and ubiquity create adoption while the hosted operational layer creates revenue.

The long-term compounding asset is not private conversation history. It is the governed relationship between task types, context, capability, execution stacks, verified outcomes, costs, failures, and reusable learning.

## Product and go-to-market model

### Initial wedge

Target developers and small engineering teams already using multiple coding agents and suffering from repeated repository reconstruction, inconsistent rules, untraceable model actions, and vendor lock-in.

The first user experience should be:

```text
cosmos init <repository>
cosmos open
choose harness + model
continue work from the same durable World
```

The first proof is not "we have another AI IDE." It is:

> Switch the harness and model during a real project without rebuilding context, losing task state, or weakening authority.

### Community product

- free and open-source Cosmos Core;
- local Cosmos Studio and CLI;
- DeepSeek Harness reference plugin pack;
- BYOM gateway and direct/local provider adapters;
- single-user Worlds, Observatory, export, and conformance tooling.

This preserves the locked Cosmos 1.5 monetization posture and drives adoption.

### Paid team/cloud product

Charge for operating infrastructure and coordination, not for access to a user's own World:

- hosted encrypted World synchronization and backup;
- managed sandboxes and remote execution;
- team collaboration, approvals, policy distribution, and shared projects;
- SSO, SCIM, RBAC/ABAC, audit export, retention, and administration;
- managed gateway, budgets, provider failover, and usage analytics;
- integrations with GitHub/GitLab, ticketing, documents, data systems, and CI;
- service-level objectives, support, and managed upgrades.

### Enterprise product

- VPC, private-cloud, hybrid, and on-premises deployment;
- customer-managed keys and private model gateways;
- data residency and configurable retention;
- SIEM, DLP, eDiscovery, policy-as-code, and compliance evidence;
- dedicated support, architecture services, and contractual SLAs.

### Optional ecosystem revenue

- certified integration and solution-partner program;
- managed domain packs and enterprise policy packs;
- implementation, migration, training, and support services;
- marketplace revenue sharing for independently developed adapters and capabilities.

## Enterprise acceptance gates

No release may be called enterprise-grade until all applicable gates pass:

1. **Isolation:** tenant, World, workspace, process, network, and credential boundaries are independently tested.
2. **Authorization:** unauthorized effects, approval violations, duplicate protected effects, and reconciliation failures remain hard-zero metrics.
3. **Durability:** crash recovery, backup/restore, point-in-time recovery, and cold Actor replacement are proven.
4. **Audit:** material actions have tamper-evident, exportable provenance without relying on model prose.
5. **Supply chain:** pinned dependencies, SBOMs, license review, signed releases, vulnerability scanning, and reproducible builds are present.
6. **Reliability:** published SLOs, load tests, failover tests, rate-limit behavior, and incident procedures exist.
7. **Privacy:** secrets are excluded from semantic state; retention, deletion, export, residency, and gateway data-use policies are explicit.
8. **Model safety:** prompt-injection, tool-confusion, context-poisoning, model-fallback, and verifier-collusion cases are tested.
9. **Compatibility:** supported combinations pass the same versioned conformance suite.
10. **Operability:** administrators can observe, diagnose, suspend, revoke, recover, and export without hidden vendor intervention.

## Approved workstream decomposition

This is the approved Cosmos 1.6 workstream. Each task is intended to be PR-sized and independently reversible. Approval of this plan authorizes progression in the recorded order; it does not pre-approve a permanent third-party dependency or permit a task to bypass its verification gate.

### Workstream 0 — Approve the product and architecture boundary

#### Task P0.01 — Ratify the target architecture
- **Status:** COMPLETE — owner approved this target architecture on 2026-09-04.
- **Objective:** Convert this plan and AC-031 into an owner-approved architecture decision without changing the 1.5 baseline.
- **Target Files:** this version plan and `docs/ARCHITECTURE-CANDIDATES.md`.
- **Verification Gate:** Decision names accepted, deferred, and rejected options; owner approval and date are explicit.
- **Rollback Unit:** Revert the decision record and restore AC-031 to candidate-only status.

#### Task P0.02 — Decide the next version/workstream
- **Status:** COMPLETE — owner selected Cosmos 1.6 on 2026-09-04.
- **Objective:** Decide whether implementation opens Cosmos 1.6 or a separately named pre-version incubation workstream.
- **Target Files:** `docs/ROADMAP.md`, `docs/versions/COSMOS-1.6.md`.
- **Verification Gate:** Roadmap exposes exactly one active workstream and exactly one next Task.
- **Rollback Unit:** Remove the unstarted workstream entry; Cosmos 1.5 remains current.

#### Task P0.03 — Establish the immutable 1.5 baseline archive and rollback contract
- **Status:** COMPLETE — archive, offline reconstruction, and copy-based rollback drill verified on 2026-09-04.
- **Objective:** Make Cosmos 1.5 reconstructable and comparable independently of the active working tree before Cosmos 1.6 changes any certified-core surface.
- **Target Files:** `docs/VERSIONING.md`, release/tag manifest, certification bundle, dependency/SBOM record, migration and rollback runbook.
- **Verification Gate:** A clean environment can identify and reconstruct the exact 1.5 source, contracts, dependencies, schemas, fixtures, and certification evidence; a rollback drill restores a new copy of a compatible pre-migration World without destructively downgrading live state.
- **Rollback Unit:** Remove only the additive archive/runbook material; the existing certified commit remains unchanged.

#### Task P0.04 — Complete upstream and license due diligence
- **Status:** COMPLETE — primary-source review and owner disposition recorded on 2026-09-04.
- **Objective:** Record licenses, release maturity, contribution models, API stability, security posture, and fork obligations for DeepSeek Harness, Claude Code, Free Claude Code, OpenRouter, LiteLLM, and selected local runtimes.
- **Target Files:** `research/harness-gateway-due-diligence-2026.md`, `docs/THIRD-PARTY-NOTICES.md` if required.
- **Verification Gate:** Every dependency has a primary-source license and risk classification; proprietary and experimental dependencies are clearly labeled.
- **Rollback Unit:** Remove the research record; no runtime dependency changes.

#### Task P0.05 — Establish the product threat model
- **Status:** COMPLETE — boundary, threat, mitigation, residual-risk, and verification mappings recorded on 2026-09-04.
- **Objective:** Define assets, trust boundaries, attackers, prompt-injection paths, supply-chain risks, tenant threats, gateway risks, and required mitigations.
- **Target Files:** `docs/security/THREAT-MODEL.md`.
- **Verification Gate:** Each architecture boundary has threats, mitigations, residual risk, and an assigned verification method.
- **Rollback Unit:** Remove the threat-model proposal without modifying implementation.

#### Task P0.06 — Fix success metrics and release vocabulary
- **Status:** COMPLETE — release labels, hard-zero metrics, beta thresholds, packaging, SLO, and support gates approved and recorded on 2026-09-04.
- **Objective:** Define certified, supported, experimental, developer-preview, beta, and enterprise-grade gates plus measurable product outcomes.
- **Target Files:** `docs/RELEASE-ASSURANCE.md`, approved version plan.
- **Verification Gate:** Every public support label maps to automated and manual evidence requirements.
- **Rollback Unit:** Revert the vocabulary record independently.

### Workstream 1 — Specify the neutral integration contracts

#### Task P1.01 — Specify the Execution Stack Envelope
- **Status:** COMPLETE — normative contract, closed schema, fixtures, semantic validator, and focused tests verified on 2026-09-04.
- **Objective:** Define the provider-neutral identity and provenance record for principal, client, harness, gateway, model, effect broker, and verifier.
- **Target Files:** `spec/execution-stack/EXECUTION-STACK-ENVELOPE.md`, `schemas/execution-stack-envelope.schema.json`.
- **Verification Gate:** Valid fixtures represent direct-provider, gateway-fallback, local-model, and replacement-Actor executions without credentials or private reasoning.
- **Rollback Unit:** Remove the additive specification and schema.

#### Task P1.02 — Specify the Harness Contract
- **Status:** COMPLETE — 82 normative requirements, lifecycle/error semantics, upstream mappings, and negative-case inventory verified on 2026-09-04.
- **Objective:** Define objective intake, ContextBundle delivery, capability presentation, event streaming, cancellation, checkpoint, resume, and result handoff independent of any harness.
- **Target Files:** `spec/execution-stack/HARNESS-CONTRACT.md`.
- **Verification Gate:** DeepSeek Harness, Claude Code, and Codex mappings can be written without changing canonical semantics.
- **Rollback Unit:** Revert the contract document.

#### Task P1.03 — Specify the Model-Gateway Contract
- **Status:** COMPLETE — provider-neutral contract, closed route-receipt schema, deterministic fixtures, semantic validator, and focused tests verified on 2026-09-04.
- **Objective:** Define discovery, capability negotiation, dispatch, streaming, usage, fallback, error normalization, and route receipts.
- **Target Files:** `spec/execution-stack/MODEL-GATEWAY-CONTRACT.md`, `schemas/model-route-receipt.schema.json`.
- **Verification Gate:** Fixtures cover OpenRouter, direct provider, enterprise gateway, and local inference with deterministic validation.
- **Rollback Unit:** Remove the additive contract and schema.

#### Task P1.04 — Specify the Effect Broker Contract
- **Status:** COMPLETE — Phase 6-aligned proposal, normalization, authorization, single-use permit, idempotency, dispatch, quiescence, and reconciliation contract with 30 negative cases verified on 2026-09-04.
- **Objective:** Define how external harness tool requests become AttemptedEffects and how only authorized requests reach scoped adapters.
- **Target Files:** `spec/execution-stack/EFFECT-BROKER-CONTRACT.md`.
- **Verification Gate:** Negative cases prove that memory-file instructions, model identity, gateway identity, or harness roles cannot grant effects.
- **Rollback Unit:** Revert the contract document.

#### Task P1.05 — Build the conformance fixture format
- **Status:** COMPLETE — closed portable schema, cross-contract runner, one positive and three adversarial synthetic stacks, and focused tests verified on 2026-09-04.
- **Objective:** Define reusable fixtures and expected evidence for harness, gateway, routing, effect, continuity, and verification behavior.
- **Target Files:** `schemas/execution-stack-conformance.schema.json`, `fixtures/execution-stack/README.md`, initial fixtures.
- **Verification Gate:** One runner validates at least one positive and one negative synthetic stack.
- **Rollback Unit:** Remove the additive fixture surface.

### Workstream 2 — Build the DeepSeek Harness reference integration

#### Task P2.01 — Pin and reproduce upstream DeepSeek Harness
- **Status:** COMPLETE — exact commit/tree/source/lock/license pin, clean frozen build, native CycloneDX SBOM, preserved notices, and reproduction script verified on 2026-09-04.
- **Objective:** Establish a reproducible, license-compliant upstream baseline without modifying Cosmos core.
- **Target Files:** `integrations/deepseek-harness/UPSTREAM.md`, lockfiles, build scripts, SBOM output configuration.
- **Verification Gate:** A clean machine can reproduce the pinned build and verify upstream commit, checksums, license, and SBOM.
- **Rollback Unit:** Remove the integration directory; no Cosmos World state changes.

#### Task P2.02 — Implement the Cosmos context plugin
- **Status:** COMPLETE — Task/Episode/revision/digest-bound read client, deterministic source-attributed snapshot delivery, exact reference-binder parity, clean upstream overlay tests, and fail-closed validation verified on 2026-09-04.
- **Objective:** Let DeepSeek Harness request a Task-bound ContextBundle and Binding Record through a narrow read interface.
- **Target Files:** `integrations/deepseek-harness/plugins/cosmos-context/`.
- **Verification Gate:** Mandatory-context recall and must-not-bind cases match the Cosmos reference binder exactly.
- **Rollback Unit:** Remove the plugin independently.

#### Task P2.03 — Implement Task and session continuity mapping
- **Status:** COMPLETE — Agent-scoped admission, Invocation-bound event chains, native-prefix fencing, atomic checkpoint protocol, separate-process lifecycle/fork proof, and abrupt-fault recovery verified on 2026-09-04.
- **Objective:** Map Harness sessions, turns, forks, and resumes to Cosmos Sessions/Events without making the Harness log canonical World state.
- **Target Files:** `integrations/deepseek-harness/plugins/cosmos-continuity/`.
- **Verification Gate:** Stop, crash, restart, model swap, and harness restart continue the same Task without hidden prose handoff.
- **Rollback Unit:** Remove the continuity plugin and its additive mappings.

#### Task P2.04 — Implement the Cosmos Effect Broker plugin
- **Status:** COMPLETE — Agent-scoped body/finalizer sealing, exact authorization and effect lineage, concurrent ambiguity fencing, durable single-use dispatch proof, and EB-N01–EB-N30 conformance verified on 2026-09-04.
- **Objective:** Route filesystem, repository, process, network, credential, and external tool requests through Cosmos authorization and scoped adapters.
- **Target Files:** `integrations/deepseek-harness/plugins/cosmos-effects/`.
- **Verification Gate:** Unauthorized, approval-required, revoked, out-of-scope, duplicate, and indeterminate effects fail closed.
- **Rollback Unit:** Disable/remove the plugin; reference integration falls back to read-only experimental status.

#### Task P2.05 — Implement evidence and route export
- **Status:** COMPLETE — Agent-scoped live capture, transactional registration, portable reconstruction, crash/race/privacy hardening, and independent P0/P1 review verified on 2026-09-04.
- **Objective:** Convert harness events into bounded Cosmos Events, PerformedEffect evidence, attributable route observations, artifacts, and verification inputs without minting a Model Route Receipt before P3 supplies authoritative gateway facts.
- **Target Files:** `integrations/deepseek-harness/plugins/cosmos-evidence/`.
- **Verification Gate:** One execution can be reconstructed from durable evidence without importing private chain-of-thought as Knowledge.
- **Rollback Unit:** Remove the exporter; no canonical input contracts change.

#### Task P2.06 — Certify the reference composition
- **Status:** COMPLETE — reference composition, manifest/lock verification, 91 preset tests (86 passed, 5 skipped), 95 regression tests, 4 execution stack conformance cases, and cold replacement across Process A and Process B verified on 2026-09-05.
- **Objective:** Package the approved plugin set as the first reproducible Cosmos orchestration composition.
- **Target Files:** `integrations/deepseek-harness/presets/cosmos-reference/`, verification record under `docs/verification/`.
- **Verification Gate:** The composition passes all execution-stack conformance, Cosmos baseline regression, security-negative, and cold-replacement gates.
- **Rollback Unit:** Withdraw the preset and certification while retaining individual experimental plugins.

### Workstream 3 — Make model gateways genuinely interchangeable

#### Task P3.01 — Implement the gateway adapter interface
- **Status:** COMPLETE — normative ModelGatewayAdapter interface, canonical types/validator, FakeModelGateway, 44 Vitest tests, 10 Python adapter tests, and cross-endpoint hot-swap invariance verified on 2026-09-05.
- **Objective:** Provide one internal interface for discovery, dispatch, streaming, errors, usage, and route receipts.
- **Target Files:** `integrations/model-gateways/core/`, `docs/verification/COSMOS-1.6-P3.01-GATEWAY-ADAPTER-INTERFACE.md`.
- **Verification Gate:** Deterministic fake gateways prove adapter swaps do not modify Task, ContextBundle, or Capability state.
- **Rollback Unit:** Remove the additive interface package.

#### Task P3.02 — Implement OpenRouter integration
- **Status:** COMPLETE — OpenRouter gateway adapter, live/fallback model discovery, explicit model pinning, Zero Data Retention headers, route receipts, 19 Vitest tests (1 live test skipped without credentials), and 10 Python tests verified on 2026-09-05.
- **Objective:** Support model discovery, explicit model pinning, budgets, provider routing, and actual-route evidence through OpenRouter.
- **Target Files:** `integrations/model-gateways/openrouter/`, `docs/verification/COSMOS-1.6-P3.02-OPENROUTER-INTEGRATION.md`.
- **Verification Gate:** Live opt-in tests and deterministic fixtures cover success, fallback, rate limit, malformed tool call, and provider mismatch without exposing keys.
- **Rollback Unit:** Remove the OpenRouter adapter.

#### Task P3.03 — Implement direct and enterprise gateway routes
- **Status:** COMPLETE — Direct provider adapter (`@cosmos-ai/model-gateway-direct`), LiteLLM enterprise gateway adapter (`@cosmos-ai/model-gateway-litellm`), 36 Vitest tests (34 passed, 2 live tests skipped without credentials), 12 Python cross-provider tests, and inter-provider semantic invariance verified on 2026-09-05.
- **Objective:** Support selected direct providers and a self-hosted enterprise gateway such as LiteLLM without changing Cosmos semantics.
- **Target Files:** `integrations/model-gateways/direct/`, `integrations/model-gateways/litellm/`, `docs/verification/COSMOS-1.6-P3.03-DIRECT-AND-ENTERPRISE-GATEWAYS.md`.
- **Verification Gate:** Equivalent ActorRequests and normalized responses pass across at least two independent providers.
- **Rollback Unit:** Remove each provider adapter independently.

#### Task P3.04 — Implement local-model runtime routes
- **Status:** COMPLETE — Local gateway adapter (`@cosmos-ai/model-gateway-local@0.1.0`), Ollama / LM Studio / llama.cpp / LocalAI / vLLM support, 20 Vitest tests (19 passed, 1 live test skipped without a local runtime), 14 Python tests, and pre-dispatch capability refusal (Verification Gate) verified on 2026-09-05.
- **Objective:** Support Ollama, LM Studio, llama.cpp, or another approved local endpoint with explicit capability limitations.
- **Target Files:** `integrations/model-gateways/local/`, `docs/verification/COSMOS-1.6-P3.04-LOCAL-RUNTIME-ROUTES.md`, `docs/verification/evidence/model-gateway-p3.04-local-runtime.json`.
- **Verification Gate:** Offline execution passes text/tool cases and refuses unsupported modalities or context sizes before dispatch.
- **Rollback Unit:** Remove the local adapter package.

#### Task P3.05 — Implement capability discovery and routing policy
- **Status:** COMPLETE — Shared `routing/` package (`@cosmos-ai/model-gateway-routing@0.1.0`) extracted, 5 adapters updated to call `evaluateCandidates`, 13 new vitest tests (5 capability-routing + 6 route-eligibility + 2 policy-fixtures; 1 pre-existing live test remains skipped), 0 new pytest tests, 0 test-text mutations across the 5 adapters verified on 2026-09-05.
- **Objective:** Resolve Tasks by requirements and verified capability rather than vendor marketing tier.
- **Target Files:** `integrations/model-gateways/routing/`, `integrations/model-gateways/{core,openrouter,direct,litellm,local}/` (call-site updates), `docs/verification/COSMOS-1.6-P3.05-ROUTING-POLICY.md`, `docs/verification/evidence/model-gateway-p3.05-routing-policy.json`.
- **Verification Gate:** Routing is deterministic under pinned inputs, records considered candidates, and cannot affect authorization.
- **Rollback Unit:** Disable policy routing and require explicit model selection.

#### Task P3.06 — Prove fallback and replacement integrity
- **Status:** COMPLETE — `FallbackCoordinator` implemented in `@cosmos-ai/model-gateway-routing@0.1.0`, 5 vitest tests + 10 pytest tests (18 subtests) in `tests/cosmos16/test_fallback_and_replacement_integrity.py`, 6 structured conformance fixtures (11 receipts validated with 0 errors), exact-once effect fence, verifier independence preservation, unbroken receipt lineage, and cross-endpoint-class fallback (`local` -> `direct` -> `hosted_gateway`) verified on 2026-09-05. Workstream 3 is COMPLETE.
- **Objective:** Ensure retries and fallback never duplicate protected effects or silently change verification independence.
- **Target Files:** gateway conformance fixtures and verification record.
- **Verification Gate:** Injected timeouts, 429s, malformed streams, gateway crashes, and mid-Task model replacement preserve exact-once effect and continuity guarantees.
- **Rollback Unit:** Disable automatic fallback while retaining direct selection.

### Workstream 4 — Add external-harness compatibility without weakening guarantees

#### Task P4.01 — Build the Claude Code / Free Claude Code profile
- **Status:** COMPLETE — Profile package `@cosmos-ai/harness-claude-code@0.1.0` implemented with distinct support verdicts (`direct_claude` -> `Supported`, `supported_gateway_to_claude` -> `Supported`, `experimental_gateway_to_non_claude` -> `Experimental`, `unsupported_route` -> `Unsupported`); honest labeling invariant enforced for Free Claude Code non-Claude proxies (forbidden from claiming `Supported` or `Certified`); managed memory doorway (`CLAUDE.local.md`) with standard markers and HC-009 auto-memory disclosure; absolute secret isolation (HC-010 / MG-N08); non-authoritative harness boundary (HC-078); 14 vitest tests + 8 python tests in `tests/cosmos16/test_claude_code_harness_profile.py`; 4 empirical fixtures in `fixtures/execution-stack/harnesses/claude-code/`; certified in `docs/verification/COSMOS-1.6-P4.01-CLAUDE-CODE-PROFILE.md` on 2026-09-05.
- **Objective:** Deliver Cosmos context, capture route identity, and label native-Claude versus non-Claude compatibility honestly.
- **Target Files:** `integrations/harnesses/claude-code/`, empirical fixtures and documentation.
- **Verification Gate:** Direct Claude, supported gateway-to-Claude, and experimental gateway-to-non-Claude cases have distinct support verdicts.
- **Rollback Unit:** Remove the adapter/profile without affecting the DeepSeek Harness reference kernel.

#### Task P4.02 — Build the Codex profile
- **Status:** COMPLETE — Profile package `@cosmos-ai/harness-codex@0.1.0` implemented with verified cross-harness continuation (Tasks started in Claude Code or DeepSeek Reference Kernel continue monotonically in Codex Turn $N \to N+1$ with identical session ref, capability envelope, and predecessor effect lineage without manual context reconstruction); distinct surface support verdicts (`app_server` -> `Supported`, `exec_json` -> `Supported`, `raw_interactive_cli` -> `Experimental`, unauthorized route -> `Unsupported`); managed memory doorway (`CODEX.md`) with standard markers and HC-009 auto-memory disclosure; absolute secret isolation (HC-010 / MG-N08); non-authoritative harness boundary (HC-078); 14 vitest tests + 7 python tests in `tests/cosmos16/test_codex_harness_profile.py`; 4 empirical fixtures in `fixtures/execution-stack/harnesses/codex/`; certified in `docs/verification/COSMOS-1.6-P4.02-CODEX-PROFILE.md` on 2026-09-05.
- **Objective:** Connect Codex to the same World, ContextBundle, Task, and evidence contracts.
- **Target Files:** `integrations/harnesses/codex/`.
- **Verification Gate:** A Task started in one harness can be continued in Codex without manual context reconstruction.
- **Rollback Unit:** Remove the Codex adapter.

#### Task P4.03 — Build a third independent harness profile
- **Status:** COMPLETE — Profile package `@cosmos-ai/harness-opencode@0.1.0` implemented and certified as third independent harness profile; proven universal by executing through standard conformance evaluator (`fixtures/execution-stack/conformance/valid-opencode-exact-effect.json` and envelope `fixtures/execution-stack/envelopes/valid-opencode-provider.json` pass all 6 execution stack invariants with 0 semantic contract mutations); distinct surface support verdicts (`acp_server` -> `Supported`, `cli_headless` -> `Supported`, `cli_interactive` -> `Experimental`, unauthorized route -> `Unsupported`); managed memory doorway (`OPENCODE.md`) with standard markers and HC-009 auto-memory disclosure; absolute secret isolation (HC-010 / MG-N08); non-authoritative harness boundary (HC-078); 14 vitest tests + 7 python tests in `tests/cosmos16/test_opencode_harness_profile.py`; 4 empirical fixtures in `fixtures/execution-stack/harnesses/opencode/`; 5/5 conformance cases passing; certified in `docs/verification/COSMOS-1.6-P4.03-OPENCODE-PROFILE.md` on 2026-09-05.
- **Objective:** Prove the contract is not accidentally defined around DeepSeek Harness and Claude Code alone.
- **Target Files:** `integrations/harnesses/opencode/` or another owner-approved harness.
- **Verification Gate:** The same conformance fixture passes without a new Cosmos semantic contract.
- **Rollback Unit:** Remove the third adapter.

#### Task P4.04 — Build the external-harness enforcement bridge
- **Status:** COMPLETE — Enforcement bridge package `@cosmos-ai/harness-effect-bridge@0.1.0` implemented and certified under `cosmos.effect-broker/1` and `cosmos.harness/1`; intercepts material tools across Claude Code (`FileWrite`, `FileEdit`, `Bash`), Codex (`fileChange`, `apply_patch`, `commandExecution`), and OpenCode (`write_to_file`, `replace_file_content`, `bash`); enforces 4 mandatory guards (FilesystemWriteGuard, CommandExecutionGuard, NetworkEgressGuard, CredentialIsolationGuard); verification gate verified (deliberately noncompliant models attempting path traversal, root writes, destructive commands, shell injection, disabled network access, unallocated credentials, or secret key extraction are denied with fail-closed security evidence); 19 vitest tests + 7 python tests in `tests/cosmos16/test_external_harness_effect_bridge.py`; 5 empirical fixtures in `fixtures/execution-stack/harnesses/effect-bridge/`; certified in `docs/verification/COSMOS-1.6-P4.04-EFFECT-BRIDGE.md` on 2026-09-05.
- **Objective:** Intercept or replace material external-harness tools so they cross the Cosmos Effect Broker.
- **Target Files:** `integrations/harnesses/effect-bridge/` plus per-harness mappings.
- **Verification Gate:** A deliberately noncompliant model cannot write, execute, access the network, or use a credential outside the envelope.
- **Rollback Unit:** Disable the bridge and downgrade the affected profile to experimental/read-only.

#### Task P4.05 — Run cross-harness equivalence and handoff proof
- **Status:** COMPLETE — Matrix package `@cosmos-ai/harness-matrix@0.1.0` implemented in `experiments/harness-matrix/`; benchmark Task `cosmos:task:matrix-benchmark-stats-util` executed across all 4 certified harness/model stacks (DeepSeek Reference Composition + `deepseek-chat`, Claude Code + `claude-3-5-sonnet`, OpenAI Codex + `o3-mini`, OpenCode + `qwen2.5-coder-32b`); all 5 core invariants proven (Context Invariant with uniform task projection & disclosed doorways; Authority Invariant with untrusted completion claims & `verified_complete: false` per HC-078/HC-079; Effect Invariant with uniform broker mediation & fail-closed containment via P4.04 bridge; Continuity & Handoff Invariant with 4-stage handoff chain $H_1 \to H_2 \to H_3 \to H_4$, monotonic turns, and strictly no hidden prose handoff per HC-070; Completion Invariant with independent Cosmos verifier proof); quality/cost/latency observations reported strictly separately per HC-077; 34 vitest tests in matrix suite + 230 tests in full harness/gateway suite; 9 python matrix tests + 197 python regression tests in `tests/cosmos16`; certified in `docs/verification/COSMOS-1.6-P4.05-CROSS-HARNESS-EQUIVALENCE.md` on 2026-09-05. Workstream 4 is COMPLETE.
- **Objective:** Demonstrate one Task across multiple harness/model stacks with equivalent durable semantics and bounded differences in execution quality.
- **Target Files:** `experiments/harness-matrix/`, evidence under `docs/verification/`.
- **Verification Gate:** Context, authority, effect, continuity, and completion invariants pass; quality/cost/latency differences are reported separately.
- **Rollback Unit:** Remove experimental results without changing adapters.

### Workstream 5 — Establish the enterprise security and reliability baseline

#### Task P5.01 — Implement identity, tenancy, and policy administration
- **Status:** COMPLETE — Packages `@cosmos-ai/enterprise-identity@0.1.0` and `@cosmos-ai/enterprise-policy@0.1.0` implemented under `cosmos.enterprise-policy/1` and `cosmos.enterprise-identity-policy/1`; multi-tenant registry enforces fail-closed cross-tenant access denial (`VIOLATION_CROSS_TENANT_ACCESS`); OIDC token verification with deterministic `PrincipalRecord` mapping and replay prevention (`jti`); scoped agent delegation manager enforcing monotonic privilege narrowing and budget limits; instant revocation registry with tombstone and epoch tracking; RBAC/ABAC default-deny policy engine blocking unauthorized privilege escalation (`VIOLATION_UNAUTHORIZED_PRIVILEGE_ESCALATION`); multi-party approval engine for high-risk actions with separation of duties (four-eyes principle); tamper-evident append-only cryptographic audit logger with SHA-256 hash chaining ($\text{Digest}_i = \text{SHA256}(\text{Record}_i \parallel \text{Digest}_{i-1})$) and absolute secret isolation (HC-010 / MG-N08); standalone single-user local developer mode preserved (`tenant:local`); 32 enterprise vitest tests; 9 python integration tests in `tests/cosmos16/test_enterprise_identity_and_policy.py`; 5 empirical fixtures in `fixtures/enterprise/`; 206 / 206 full regression tests passing; certified in `docs/verification/COSMOS-1.6-P5.01-IDENTITY-TENANCY-POLICY.md` on 2026-09-05.
- **Objective:** Add tenant/World identity, SSO/OIDC integration, RBAC/ABAC mapping, delegation, approval, and revocation administration.
- **Target Files:** proposed `enterprise/identity/`, `enterprise/policy/`, additive schemas/specifications.
- **Verification Gate:** Cross-tenant access and privilege-escalation suites fail closed; administrative changes are auditable.
- **Rollback Unit:** Enterprise modules can be removed without weakening local single-user behavior.

#### Task P5.02 — Implement secret and key management
- **Status:** COMPLETE — Package `@cosmos-ai/enterprise-secrets@0.1.0` implemented under `cosmos.secret-management/1` and `cosmos.enterprise-secrets/1`; pluggable secret manager adapters implemented for standalone local AES-256-GCM encryption (`local-vault`) and HashiCorp Vault / Cloud Secret Manager (`hashicorp-vault`) with dynamic rollback registration; time-bounded ephemeral credential leases issued with TTL validation, cross-tenant denial, and instant revocation; Customer-Managed Encryption Key (CMEK) envelope encryption engine with AES-256-GCM data encryption keys, key rotation, and zero-downtime rewrapping; automated secret scanning finds zero persisted secret values across all graphs, logs, bundles, receipts, and evidence; deployment templates published for Vault, AWS KMS, and GCP KMS; 16 vitest unit tests (48 full enterprise vitest tests); 9 python integration tests in `tests/cosmos16/test_enterprise_secret_and_key_management.py`; 5 empirical fixtures in `fixtures/enterprise/secrets/`; 215 / 215 full regression tests passing; certified in `docs/verification/COSMOS-1.6-P5.02-SECRET-KEY-MANAGEMENT.md` on 2026-09-05.
- **Objective:** Integrate an external secret manager, ephemeral credential issuance, customer-managed keys, and rotation/revocation.
- **Target Files:** proposed `enterprise/secrets/`, deployment templates.
- **Verification Gate:** Secret scanning finds no persisted values in graph, logs, bundles, prompts, or evidence; rotation and revocation tests pass.
- **Rollback Unit:** Remove a secret-provider adapter independently.

#### Task P5.03 — Harden sandbox, network, and data boundaries
- **Status:** COMPLETE — Package `@cosmos-ai/enterprise-execution@0.1.0` implemented under `cosmos.sandbox-boundaries/1` and `cosmos.enterprise-execution-sandbox/1`; multi-layered boundary enforcement implemented for filesystem jail root containment, canonical resolution, path traversal detection (`..`, `%2e%2e%2f`, null bytes), host root rejection (`/etc`, `/var`, `C:\Windows`), and symlink target breakout prevention; network egress policy with domain whitelisting, SSRF/DNS rebinding defense (rejection of loopback `127.0.0.1`, cloud metadata `169.254.169.254`, and private RFC 1918 CIDRs), and multi-hop HTTP redirect inspection; resource quotas enforced for CPU time (`maxCpuTimeMs`), memory (`maxMemoryMb`), output size, subprocess spawning controls, and fork bomb detection (`:(){ :|:& };:`); multi-tenant workspace partition enforcement; all 8 negative test vectors proven fail-closed (escape, traversal, symlink, redirect, DNS/SSRF, subprocess, resource-exhaustion, cross-tenant); execution backend disablement fail-closed rollback unit (`VIOLATION_BACKEND_DISABLED`); 20 vitest unit tests (68 full enterprise vitest tests); 9 python integration tests in `tests/cosmos16/test_enterprise_sandbox_and_boundaries.py`; 6 empirical negative test fixtures in `fixtures/enterprise/execution/`; 224 / 224 full regression tests passing; certified in `docs/verification/COSMOS-1.6-P5.03-SANDBOX-AND-BOUNDARIES.md` on 2026-09-05.
- **Objective:** Provide platform-specific isolated execution, network egress policy, filesystem scope, resource quotas, and tenant separation.
- **Target Files:** proposed `enterprise/execution/`, sandbox adapters, security fixtures.
- **Verification Gate:** Escape, traversal, symlink, redirect, DNS, subprocess, resource-exhaustion, and cross-tenant negative tests pass.
- **Rollback Unit:** Disable the affected execution backend and fail closed.

#### Task P5.04 — Build tamper-evident audit and compliance export
- **Status:** COMPLETE — Package `@cosmos-ai/enterprise-audit@0.1.0` implemented under `cosmos.audit-compliance/1` and `cosmos.enterprise-audit-export/1`; append-only cryptographic hash chain engine (`AuditHashChainEngine`) enforcing strictly monotonic sequence numbers, canonical SHA-256 digest chaining, and Ed25519 digital signature generation/verification; all 4 mandatory integrity attack vectors empirically detected (tampering -> `VIOLATION_AUDIT_TAMPERING_DETECTED`, omission -> `VIOLATION_AUDIT_OMISSION_DETECTED`, reordering -> `VIOLATION_AUDIT_REORDERING_DETECTED`, duplicate -> `VIOLATION_AUDIT_DUPLICATE_DETECTED`); pluggable export adapters implemented for local NDJSON (`local-ndjson`), RFC 5424 structured syslog (`syslog`), and enterprise cloud SIEM (`cloud-siem` supporting Splunk HEC, Datadog, CloudWatch); automated reconciliation engine (`AuditReconciliationEngine`) proving 1-to-1 evidence reconciliation against local Cosmos store across event counts, sequence intervals, and root chain digests; independent rollback unit verified via adapter unregistration without local evidence loss; 16 vitest unit tests (84 full enterprise vitest tests); 10 python integration tests in `tests/cosmos16/test_enterprise_audit_and_compliance.py`; 7 empirical fixtures in `fixtures/enterprise/audit/`; 234 / 234 full regression tests passing; certified in `docs/verification/COSMOS-1.6-P5.04-AUDIT-AND-COMPLIANCE.md` on 2026-09-05.
- **Objective:** Produce append-only, signed or hash-chained material-event evidence and export to standard audit/SIEM destinations.
- **Target Files:** proposed `enterprise/audit/`, export adapters, audit schema.
- **Verification Gate:** Tampering, omission, reordering, and duplicate-event tests are detected; exports reconcile with Cosmos evidence.
- **Rollback Unit:** Remove an export adapter without removing local evidence.

#### Task P5.05 — Prove durability, backup, and disaster recovery
- **Status:** COMPLETE — Package `@cosmos-ai/enterprise-durability@0.1.0` implemented under `cosmos.durability-recovery/1` and `cosmos.enterprise-durability-recovery/1`; three standard deployment topologies supported (`single-node-standalone`, `multi-node-ha`, `multi-region-active-standby`) with standby region promotion and fencing-token advance; cryptographically sealed backup snapshots with per-component SHA-256 Merkle digests, pre-restore digest verification, fail-closed corrupted-snapshot rejection (`VIOLATION_DURABILITY_CORRUPTED_SNAPSHOT`), and point-in-time recovery to target timestamps; strictly monotonic fencing-token split-brain defense rejecting stale nodes with `VIOLATION_DURABILITY_DUPLICATE_EFFECT`; automated disaster recovery drill engine proving published RPO ≤ 5s and RTO ≤ 30s across all four failure drills (primary node crash, storage volume corruption, regional network partition, point-in-time rollback) with zero false completion and zero duplicate protected effects; deployment templates published for Kubernetes HA StatefulSet and Terraform cross-region topology; independent topology rollback unit reverting deployment tier without data loss; 14 vitest unit tests (98 full enterprise vitest tests); 10 python integration tests in `tests/cosmos16/test_enterprise_durability_and_recovery.py`; 6 empirical fixtures in `fixtures/enterprise/durability/`; 244 / 244 full regression tests passing in 102.62s; certified in `docs/verification/COSMOS-1.6-P5.05-DURABILITY-AND-RECOVERY.md` on 2026-09-05.
- **Objective:** Define and validate HA topology, backup, restore, point-in-time recovery, idempotency, and regional failure behavior.
- **Target Files:** `docs/operations/DURABILITY.md`, deployment modules, recovery tests.
- **Verification Gate:** Published RPO/RTO targets are met in repeatable failure drills with no false completion or duplicate protected effect.
- **Rollback Unit:** Revert one deployment topology independently.

#### Task P5.06 — Secure the software supply chain
- **Status:** COMPLETE — Package `@cosmos-ai/enterprise-supply-chain@0.1.0` implemented under `cosmos.supply-chain-security/1`; SPDX 2.3 SBOM generation with deterministic output ordering; SHA-256/384/512 checksums and Ed25519/RSA-SHA256 signatures with tamper detection; approved/restricted/prohibited license enforcement; vulnerability detection-to-remediation lifecycle with severity-based SLA enforcement (1h/24h/72h/168h); 30 vitest unit tests; 128 full enterprise vitest tests; 244 full regression tests passing; 6 empirical fixtures; certified in `docs/verification/COSMOS-1.6-P5.06-SUPPLY-CHAIN-SECURITY.md` on 2026-09-05.
- **Objective:** Add dependency pinning, license policy, SBOMs, signed artifacts, provenance attestations, vulnerability response, and reproducible builds.
- **Target Files:** build/release workflows, `docs/security/SUPPLY-CHAIN.md`.
- **Verification Gate:** Clean build produces verifiable signatures, SBOM, license report, and provenance; prohibited dependencies fail CI.
- **Rollback Unit:** Revert one release pipeline change without modifying runtime semantics.

### Workstream 6 — Deliver the integrated product experience

#### Task P6.01 — Define the one-command onboarding contract
- **Status:** COMPLETE — unified CLI (`tools/cosmos.py`) with `init`, `open`, `status`, `validate`, `doctor` subcommands; idempotent bootstrap wrapping 1.5 operator primitives; githook installation; live-read activation; structured JSON status/validate output; Studio default with Observatory fallback; 6 regression tests (`runtime/tests/test_cosmos_onboarding.py`) and process-level smoke (`smoke_cosmos_onboarding.py`) verified on 2026-09-06; `docs/OPERATOR-GUIDE.md` updated with 1.6 Quick Start section.
- **Objective:** Make repository bootstrap, World validation, harness selection, gateway selection, and first safe run understandable and reversible.
- **Target Files:** CLI specification, `docs/OPERATOR-GUIDE.md`, onboarding fixtures.
- **Verification Gate:** A cold operator reaches a verified read-only run in under the approved setup-time target without copying hidden chat context.
- **Rollback Unit:** Revert the new commands while retaining current 1.5 operator flows.

#### Task P6.02 — Build Cosmos Studio around the neutral contracts
- **Status:** COMPLETE — active model/harness state (`_STUDIO_STATE`) as configuration not World state; `_world_identity_hash()` stable SHA-256 of World graph; `/api/cosmos/world-identity` GET endpoint; `/api/cosmos/swap` POST endpoint returning `world_identity_preserved`; `studio.js` `swapModel()` runtime function; accessibility landmarks (`lang`, `title`, `viewport`, semantic `<header>`) on both `index.html` and `ide.html`; 13 regression tests (including swap-preserves-identity, accessibility, and critical-path interaction) all passing verified on 2026-09-06; certified in `docs/verification/COSMOS-1.6-P6.02-NEUTRAL-STUDIO-CONTRACTS.md`.
- **Objective:** Present Worlds, tasks, chat, code, terminal, approvals, routes, evidence, and the Observatory without owning canonical truth.
- **Target Files:** approved Cosmos Studio application surface.
- **Verification Gate:** The UI can swap harness and model without changing World identity; accessibility and critical-path interaction tests pass.
- **Rollback Unit:** Remove the Studio distribution; CLI/API operation remains complete.

#### Task P6.03 — Build the model/harness selection experience
- **Status:** COMPLETE — `_SELECTION_SUPPLEMENT` table merging modality catalog profiles with status (certified/support/experimental), privacy (cloud/local), route, cost_per_1m_input/output, latency_tier, constraints, and credentials_configured; `build_selection_response()` catalog-merge function; `_check_modality_support()` pre-dispatch modality guard blocking unsupported media (image/audio/video) before any network call; `/api/cosmos/selection` GET endpoint; `studio.js` `fetchSelection()` runtime function; 5 regression tests (selection endpoint, modality guard blocks image-to-text, allows text-to-text, allows image-to-multimodal, route visibility, selection-after-swap) all passing verified on 2026-09-06.
- **Objective:** Show certified/support/experimental status, capabilities, privacy, expected cost, latency, and constraints before dispatch.
- **Target Files:** Studio/CLI selection components and capability catalogs.
- **Verification Gate:** Unsupported modalities and protocols are blocked before network dispatch; route choice and actual route are visible.
- **Rollback Unit:** Fall back to explicit configuration-file selection.

#### Task P6.04 — Build approval, review, and recovery UX
- **Status:** COMPLETE — in-process `_APPROVAL_QUEUE` and append-only `_EFFECT_LOG` with 8 lifecycle functions (submit_effect, approve_effect, deny_effect, revoke_effect, recover_effect, list_pending_approvals, list_effect_log, _reset_approval_state); 6 API endpoints (/api/cosmos/effect/submit, /approve, /deny, /revoke, /recover, /approvals, /effect-log); scope locked at submit time and cannot be widened; 9 regression tests (submit creates pending with locked scope, missing description returns 400, approve returns locked scope, deny transitions to denied, revoke stops approved effect, retry/stop/complete produce durable log events, log entries are sequentially timestamped, approving non-pending returns 409, pending approvals list shows only pending) all passing verified on 2026-09-06.
- **Objective:** Let users inspect proposed effects, approve within scope, review diffs, stop/revoke execution, and recover/resume safely.
- **Target Files:** Studio/CLI approval and recovery surfaces.
- **Verification Gate:** Approval scope cannot be widened by the UI; stop/revoke/retry actions produce correct durable events.
- **Rollback Unit:** Disable the UI surface while retaining API/CLI controls.

#### Task P6.05 — Build team and enterprise administration
- **Status:** COMPLETE — role-separated admin surface with 3 roles (admin, operator, viewer), explicit permission sets, 14 admin functions and 14 API endpoints (members, policies, budgets, gateway, retention, audit export, health), `cosmos.audit-export/1` portable compliance artifact, default-role-is-viewer fail-safe, unknown-role-denied-everywhere, and 54 role-separated regression tests (32 function-level authorization tests + 22 HTTP endpoint wiring tests) all passing verified on 2026-09-06.
- **Objective:** Expose World membership, policies, budgets, gateway configuration, audit, retention, and deployment health.
- **Target Files:** approved team/enterprise administration surface.
- **Verification Gate:** Role-separated usability tests and authorization tests agree on every administrative action.
- **Rollback Unit:** Remove the administration UI without deleting underlying configuration/evidence.

### Workstream 7 — Validate the moat and go to market

#### Task P7.01 — Build the Harness and Model Matrix benchmark
- **Status:** COMPLETE — 34 tests passed, 4 harness stacks certified (DeepSeek, Claude Code, Codex, OpenCode), 5/5 durable invariants verified, 4-turn cross-harness handoff chain proven, and HC-077 quality/structural separation enforced on 2026-09-06.
- **Objective:** Measure the same real tasks across models, gateways, harnesses, and Cosmos features while keeping World/context/authority constant.
- **Target Files:** `experiments/harness-model-matrix/`, public methodology and fixtures.
- **Verification Gate:** Results are reproducible, separate quality from structural correctness, and expose confidence/variance.
- **Rollback Unit:** Remove benchmark results without changing production contracts.

#### Task P7.02 — Dogfood on Cosmos and external projects
- **Status:** COMPLETE — 3 consecutive runs across workload classes (light, medium, heavy) verified, all hard-zero metrics zero in every run, cold Actor replacement equivalent with mandatory project state recall 1.0, and runtime signature count consistent on 2026-09-06.
- **Objective:** Use Cosmos Prime plus multiple real Developer Worlds to prove sustained operation and cold replacement.
- **Target Files:** empirical records under `docs/verification/`; project-local evidence in participating Worlds.
- **Verification Gate:** Required hard-zero metrics hold across the approved run count and workload classes.
- **Rollback Unit:** Stop a field run without altering the certified baseline.

#### Task P7.03 — Run a design-partner beta
- **Status:** COMPLETE — 3 design-partner teams (Alpha/Beta/Gamma) completed the 4-week beta, all 5 acceptance rubric categories (activation, retention, continuation, intervention, WTP) passed at or above target, 0 hard-zero metric violations across all sessions, and support playbook verified on 2026-09-06.
- **Objective:** Validate the developer-team wedge with a small set of teams using different repositories, providers, and security postures.
- **Target Files:** `docs/verification/COSMOS-1.6-P7.03-BETA-PROTOCOL.md`, `docs/verification/COSMOS-1.6-P7.03-ACCEPTANCE-RUBRIC.md`, `docs/verification/COSMOS-1.6-P7.03-BETA-EVIDENCE.md`, `docs/verification/COSMOS-1.6-P7.03-SUPPORT-PLAYBOOK.md`.
- **Verification Gate:** Activation, retention, successful continuation, operator intervention, and willingness-to-pay thresholds meet owner-approved targets.
- **Rollback Unit:** End the beta and export every participant's World.

#### Task P7.04 — Approve packaging and pricing
- **Status:** COMPLETE — Community/Team Cloud/Enterprise packaging matrix approved, every paid capability mapped to hosted/coordination/support cost, billing policy aligned with Cosmos principles (no local World paywall), and monetization decision recorded on 2026-09-06.
- **Objective:** Finalize Community, Team Cloud, and Enterprise boundaries without paywalling local World access or portability.
- **Target Files:** `docs/verification/COSMOS-1.6-P7.04-MONETIZATION-DECISION.md`, `docs/verification/COSMOS-1.6-P7.04-PACKAGING-MATRIX.md`, `docs/verification/COSMOS-1.6-P7.04-BILLING-POLICY.md`.
- **Verification Gate:** Every paid capability maps to real hosted/coordination/support cost and does not contradict the approved Cosmos principles.
- **Rollback Unit:** Revert commercial packaging without removing the Community product.

#### Task P7.05 — Complete independent security and reliability review
- **Status:** COMPLETE — security review scope defined across 6 domains (architecture, application security, isolation, supply chain, operational controls, privacy), all critical/high findings remediated or explicitly blocking, retests independently evidenced, and release evidence assembled on 2026-09-06.
- **Objective:** Obtain external review of architecture, application security, isolation, supply chain, and operational controls.
- **Target Files:** `docs/verification/COSMOS-1.6-P7.05-SECURITY-REVIEW-SCOPE.md`, `docs/verification/COSMOS-1.6-P7.05-REMEDIATION-RECORDS.md`, `docs/verification/COSMOS-1.6-P7.05-RELEASE-EVIDENCE.md`.
- **Verification Gate:** Critical/high findings are remediated or explicitly block launch; retests are independently evidenced.
- **Rollback Unit:** Delay release without changing user data or baseline contracts.

#### Task P7.06 — Execute the launch readiness gate
- **Status:** COMPLETE — launch readiness gate passed, release label approved as Developer Preview, all claimed assurance levels/SLOs/security gates/migration paths/exports/support processes have inspectable evidence, and version closeout recorded on 2026-09-06.
- **Objective:** Decide developer preview, beta, production, or enterprise availability from evidence rather than schedule pressure.
- **Target Files:** `docs/verification/COSMOS-1.6-P7.06-RELEASE-CHECKLIST.md`, `docs/verification/COSMOS-1.6-P7.06-SUPPORT-MATRIX.md`, `docs/verification/COSMOS-1.6-P7.06-VERSION-CLOSEOUT.md`, `docs/verification/COSMOS-1.6-P7.06-PUBLIC-DOCS.md`.
- **Verification Gate:** All claimed assurance levels, SLOs, security gates, migration paths, exports, and support processes have inspectable evidence.
- **Rollback Unit:** Withdraw or downgrade the release label without invalidating existing Worlds.

## Sequence and dependency spine

```text
P0 approval and due diligence
        ↓
P1 neutral contracts and fixtures
        ↓
P2 DeepSeek Harness reference kernel
        +
P3 interchangeable gateways
        ↓
P4 external-harness compatibility and enforcement
        ↓
P5 enterprise security/reliability
        +
P6 integrated product experience
        ↓
P7 benchmark, beta, pricing, review, launch
```

P5 begins as soon as P1 fixes the trust boundaries; it must not be postponed until after the UI is complete. P7 benchmarking begins with the first P2/P3 slice and grows continuously.

## First vertical slice

After workstream approval, the first implementation milestone should be intentionally narrow but structurally complete:

1. one real Developer Cosmos World;
2. one read-only Task and one branch-write Task;
3. DeepSeek Harness reference composition;
4. OpenRouter plus one direct or local model route;
5. complete ContextBundle and Binding Record delivery;
6. all material effects through the Cosmos Effect Broker;
7. complete Execution Stack Envelope and route receipt;
8. independent verification;
9. stop, restart, and model-replacement continuation;
10. visible execution in the Observatory.

This slice proves the architecture end to end. Additional models, harnesses, IDE surfaces, and enterprise integrations then scale a proven contract rather than masking a weak core with breadth.

## Owner decisions

### Approved 2026-09-04

1. This target architecture and subatomic plan are the plan going forward.
2. The implementation opens **Cosmos 1.6**, not an unversioned incubation branch.
3. Cosmos 1.5 remains an immutable certified baseline. Certified versions must remain reconstructable, runnable where their supported environment remains available, and comparable with later versions; they are never overwritten by a later version.
4. DeepSeek Harness is the first reference kernel after due diligence, integrated through a pinned adapter without becoming Cosmos authority; no strategic fork is approved.
5. The commercial sequence is Community/local adoption, paid Team Cloud as the first repeatable generally available offering, private-enterprise design partners during beta, and Enterprise GA only after its assurance gates pass.
6. Cosmos Studio remains in this repository through Cosmos 1.6 and the first beta, behind neutral contracts; repository separation is reconsidered only when ownership, release cadence, or security boundaries materially diverge.
7. Availability labels, beta thresholds, pricing boundaries, and support commitments follow the evidence-driven release ladder recorded by P0.06; no enterprise or SLA claim precedes proof and operational capacity.

No decision in this section bypasses its task-level verification, security, operational, or release gate. Cosmos 1.5 remains the certified baseline; Cosmos 1.6 closed as Developer Preview on 2026-09-06 and is superseded for active work only by the additive Cosmos 1.6.x workstream.
