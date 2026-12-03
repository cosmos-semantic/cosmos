# Cosmos Roadmap


> **Product-first reset — 2026-10-10 (ACTIVE):** The operator paused the Launch-Convergence programme below and made [the Product-First Plan](plans/2026-10-10-PRODUCT-FIRST-PLAN.md) the active execution plan: make the core loop (install → attach → bind real context → remember → continue in a new session) work end to end before any further certification work. Reasons and verified defects: [Product Reality Audit](audits/2026-10-10-PRODUCT-REALITY-AUDIT.md). Historical roadmap status below is unchanged.

> **Execution freeze — 2026-09-22 (PAUSED 2026-10-10):** The operator has activated the [Cosmos Launch-Convergence Master Plan](plans/2026-09-22-LAUNCH-CONVERGENCE-MASTER-PLAN.md) and [DEC-2026-0922-01](../governance/decisions/DEC-2026-0922-01-LAUNCH-CONVERGENCE-FREEZE.md). Until that programme is closed, it governs execution order and freezes new feature/capability development. This notice does not rewrite historical roadmap status.

The approved original plan is preserved verbatim in `ORIGINAL-PLAN.md`. This file is the living execution map.

## Status vocabulary

- **PLANNED** — approved at phase level but not yet decomposed for execution.
- **IN PROGRESS** — phase has begun.
- **BLOCKED** — cannot progress until a recorded blocker is resolved.
- **COMPLETE** — all approved subatomic tasks and verification gates for the phase have passed.

## Phase 1 — Establish the architecture

**Status: COMPLETE**

Objective: establish the durable architectural foundation before runtime implementation.

Foundation bootstrap:
- [x] Preserve the approved original plan verbatim.
- [x] Establish the canonical model entry point.
- [x] Record the initial vision.
- [x] Record the initial architecture.
- [x] Record project principles/invariants.
- [x] Record initial terminology.
- [x] Record the execution protocol.
- [x] Establish this living roadmap.
- [x] Decompose Phase 1 into approved PR-sized tasks.

Canonical decomposition:
- `docs/phases/PHASE-1.md`

Approved task sequence:
- [x] P1.01 — Foundation audit and traceability
- [x] P1.02 — Define the Cosmos system boundary
- [x] P1.03 — Define the architectural component model
- [x] P1.04 — Establish the conceptual semantic graph contract
- [x] P1.05 — Harden invariants and define failure modes
- [x] P1.06 — Specify conceptual interfaces between major layers
- [x] P1.07 — Create three architecture reference scenarios
- [x] P1.08 — Establish the research provenance surface
- [x] P1.09 — Run the Phase 1 cold-start architecture walk test
- [x] P1.10 — Phase 1 closeout and Phase 2 readiness gate

**Phase 1 closeout evidence:** `docs/verification/PHASE-1-CLOSEOUT.md`

**Phase 1 is closed.**

## Phase 2 — Define the Cosmos primitives

**Status: COMPLETE**

Define the precise ontology for nodes, edges, artifacts, events, tasks, capabilities, knowledge, context bundles, sessions, and actors.

Canonical decomposition:
- `docs/phases/PHASE-2.md`

Approved task sequence:
- [x] P2.01 — Fix the ontology axioms and type hierarchy
- [x] P2.02 — Define stable identity, references, and the common record envelope
- [x] P2.03 — Define provenance, authority, and temporal metadata
- [x] P2.04 — Define semantic-content primitives
- [x] P2.05 — Define work and execution-boundary primitives
- [x] P2.06 — Define Edge and the core relation registry
- [x] P2.07 — Define ontology-wide validation and semantic integrity rules
- [x] P2.08 — Define canonical serialization and machine schemas
- [x] P2.09 — Build ontology fixtures and run cross-domain structural validation
- [x] P2.10 — Phase 2 cold-start and Phase 3 readiness closeout

**Phase 2 closeout evidence:** `docs/verification/PHASE-2-CLOSEOUT.md`

**Phase 2 is closed.**

## Phase 3 — Solve context binding

**Status: COMPLETE**

Define how Cosmos finds knowledge, determines applicability, binds the minimum sufficient context, and proves that governing knowledge reaches the task that needs it.

Canonical decomposition:
- `docs/phases/PHASE-3.md`

Approved task sequence:
- [x] P3.01 — Define binding semantics and success criteria
- [x] P3.02 — Define Task anchoring and semantic seed resolution
- [x] P3.03 — Define candidate discovery and graph traversal
- [x] P3.04 — Define applicability and scope evaluation
- [x] P3.05 — Define governing context, precedence, and conflict handling
- [x] P3.06 — Define relevance, ranking, and minimum-sufficient selection
- [x] P3.07 — Define ContextBundle construction and Binding Record traceability
- [x] P3.08 — Define context-reachability and omission verification
- [x] P3.09 — Build a reference binder and cross-domain binding fixtures
- [x] P3.10 — Phase 3 cold-start and Phase 4 readiness closeout

**Phase 3 closeout evidence:** `docs/verification/PHASE-3-CLOSEOUT.md`

**Phase 3 is closed.**

## Phase 4 — Design durable learning

**Status: COMPLETE**

Define governed knowledge accretion, provenance, lifecycle, validation, staleness, supersession, contradictions, evidence, and ownership.

Canonical decomposition:
- `docs/phases/PHASE-4.md`

Approved task sequence:
- [x] P4.01 — Define lifecycle semantics and legal state transitions
- [x] P4.02 — Define candidate intake, provenance, and evidence attachment
- [x] P4.03 — Define validation evidence classes and threshold policies
- [x] P4.04 — Define ownership, transition authority, and specially governed Knowledge
- [x] P4.05 — Define activation, scope, confidence, and governing eligibility
- [x] P4.06 — Define staleness, reverification, and currency policy
- [x] P4.07 — Define contradiction and duplicate/overlap evaluation
- [x] P4.08 — Define supersession, rejection, and lifecycle transition evidence
- [x] P4.09 — Build a reference lifecycle evaluator and cross-domain learning fixtures
- [x] P4.10 — Phase 4 cold-start and Phase 5 readiness closeout

**Phase 4 closeout evidence:** `docs/verification/PHASE-4-CLOSEOUT.md`

**Phase 4 is closed.**

## Phase 5 — Build the maintenance loop

**Status: COMPLETE**

Define and implement environmental maintenance: learning extraction, graph updates, deduplication, contradiction detection, staleness checks, generated indexes, and context-reachability tests.

Canonical decomposition:
- `docs/phases/PHASE-5.md`

Approved task sequence:
- [x] P5.01 — Define maintenance run semantics, job model, and safety invariants
- [x] P5.02 — Define durable-learning extraction from completed work
- [x] P5.03 — Define governed semantic update planning and graph-health maintenance
- [x] P5.04 — Define staleness and reverification maintenance jobs
- [x] P5.05 — Define contradiction, duplicate, and overlap maintenance scans
- [x] P5.06 — Define derivative index, map, and navigation rebuilding
- [x] P5.07 — Define context-reachability regression maintenance
- [x] P5.08 — Define the deterministic maintenance cycle and maintenance evidence
- [x] P5.09 — Build a reference maintenance engine and cross-domain maintenance fixtures
- [x] P5.10 — Phase 5 cold-start and Phase 6 readiness closeout

**Phase 5 closeout evidence:** `docs/verification/PHASE-5-CLOSEOUT.md`

**Phase 5 is closed.**

## Phase 6 — Separate intelligence from authority

**Status: COMPLETE**

Define model freedom inside hard capability and runtime boundaries, including scoped filesystem, repository, network, credential, tool, destructive-action, and approval controls.

Canonical decomposition:
- `docs/phases/PHASE-6.md`

Approved task sequence:
- [x] P6.01 — Define attempted-effect and authorization-decision semantics
- [x] P6.02 — Define Actor identity, principal resolution, grantee matching, and delegation
- [x] P6.03 — Define action, resource, effect scope, and constraint matching
- [x] P6.04 — Define capability composition, precedence, and default-deny evaluation
- [x] P6.05 — Define approval, elevation, validity, and revocation semantics
- [x] P6.06 — Define filesystem, repository, network, credential, and tool capability profiles
- [x] P6.07 — Define destructive/high-impact actions and evidence obligations
- [x] P6.08 — Define Capability Envelope and runtime enforcement contract
- [x] P6.09 — Build a reference authorization evaluator and cross-domain capability fixtures
- [x] P6.10 — Phase 6 cold-start and Phase 7 readiness closeout

**Phase 6 closeout evidence:** `docs/verification/PHASE-6-CLOSEOUT.md`

**Phase 6 is closed. Phase 7 decomposition is approved.**

## Phase 7 — Build the execution runtime

**Status: COMPLETE**

Implement the runtime flow from objective to task interpretation, graph traversal, context binding, model selection, capability assignment, sandboxed execution, evidence capture, learning extraction, and graph maintenance.

Canonical decomposition:
- `docs/phases/PHASE-7.md`

Approved task sequence:
- [x] P7.01 — Define and implement the execution-runtime foundation
- [x] P7.02 — Implement objective intake, Task interpretation, and execution packaging
- [x] P7.03 — Integrate context binding and runtime input assembly
- [x] P7.04 — Implement interchangeable Actor/model adapters and model routing
- [x] P7.05 — Implement Capability Envelope generation/consumption and pre-effect enforcement
- [x] P7.06 — Implement sandbox, tool/resource adapters, and credential mediation
- [x] P7.07 — Implement the execution loop, PerformedEffect reconciliation, artifacts/events, and completion
- [x] P7.08 — Implement retries, timeouts, cancellation, concurrency, and resumability
- [x] P7.09 — Integrate learning/maintenance handoff and build end-to-end runtime conformance tests
- [x] P7.10 — Phase 7 cold-start and Phase 8 readiness closeout

**Phase 7 closeout evidence:** `docs/verification/PHASE-7-CLOSEOUT.md`

**Phase 7 is closed.**

## Phase 8 — Prove Cosmos in three environments

**Status: COMPLETE**

Prove empirically that the same primitives and the same Phase 7 runtime support:
1. Personal Cosmos.
2. Developer Cosmos.
3. Company Cosmos.

Canonical decomposition:
- `docs/phases/PHASE-8.md`

Approved task sequence:
- [x] P8.01 — Define the empirical proof protocol and acceptance gates
- [x] P8.02 — Build the reusable environment-pack and proof harness
- [x] P8.03 — Construct the Personal Cosmos proof environment
- [x] P8.04 — Execute and validate the Personal Cosmos proof
- [x] P8.05 — Construct the Developer Cosmos proof environment
- [x] P8.06 — Execute and validate the Developer Cosmos proof
- [x] P8.07 — Construct the Company Cosmos proof environment
- [x] P8.08 — Execute and validate the Company Cosmos proof
- [x] P8.09 — Run the cross-environment abstraction audit and stress proof
- [x] P8.10 — Phase 8 cold-start closeout and Phase 9 readiness

**Phase 8 closeout evidence:** `docs/verification/PHASE-8-CLOSEOUT.md`

**Phase 8 is closed.**

## Phase 9 — Cosmos builds Cosmos

**Status: COMPLETE**

Make this repository a functioning Cosmos environment such that a cold model can continue the project correctly from repository state alone.

Canonical decomposition:
- `docs/phases/PHASE-9.md`

Approved task sequence:
- [x] P9.01 — Define the self-hosting proof contract and repository authority model
- [x] P9.02 — Build the repository semantic projection and stable project identity layer
- [x] P9.03 — Construct the live Cosmos self-hosting environment and synchronization/currentness contract
- [x] P9.04 — Prove cold project reconstruction and context binding for “Continue building Cosmos”
- [x] P9.05 — Execute the first bounded Cosmos-on-Cosmos repository change
- [x] P9.06 — Close the self-hosted learning and maintenance loop
- [x] P9.07 — Prove interruption, resume, model replacement, and multi-worker continuity in the self-hosted world
- [x] P9.08 — Run the two-generation cold continuation proof
- [x] P9.09 — Run the full self-hosting conformance and architecture audit
- [x] P9.10 — Final Cosmos self-hosting closeout

**Phase 9 closeout evidence:** `docs/verification/PHASE-9-CLOSEOUT.md`

**Phase 9 is closed.**

**Original phase-roadmap next action:** None — the approved Phases 1–9 roadmap is complete.

## Post-roadmap version work — Cosmos 1.5

**Status: COMPLETE**

The owner approved Cosmos 1.5 as the certified baseline family on 2026-09-01.

This work does not create Phase 10 and does not modify the immutable original plan.

Canonical version plan:
- `docs/versions/COSMOS-1.5.md`

Approved task sequence:
- [x] V1.5.01 — Certify and freeze the Cosmos 1.5 baseline
- [x] V1.5.02 — Build the read-only Cosmos Observatory
- [x] V1.5.03 — Publish the practical Cosmos 1.5 operator guide
- [x] V1.5.04 — Establish the empirical test program and execute initial baseline runs

**Cosmos 1.5 baseline certification:** `docs/verification/COSMOS-1.5-BASELINE-CERTIFICATION.md`

**V1.5.02 verification:** `docs/verification/COSMOS-1.5-OBSERVATORY.md`

**V1.5.03 verification:** `docs/verification/COSMOS-1.5-OPERATOR-GUIDE.md`

**V1.5.04 verification:** `docs/verification/COSMOS-1.5-EMPIRICAL-BASELINE.md`

**Cosmos 1.5 implementation workstream is complete.**

**Current operating activity:** empirical use on real workloads and evidence collection under `docs/EMPIRICAL-TEST-PROGRAM.md`.

**Historical transition:** Cosmos 1.6 was approved on 2026-09-04. Cosmos 1.5 remains the immutable certified comparison and rollback baseline.

## Post-roadmap version work — Cosmos 1.6

**Status: COMPLETE**

The owner approved Cosmos 1.6 and its harness-gateway platform target architecture on 2026-09-04. Cosmos 1.6 closed on 2026-09-06 at closeout commit `81596bb` (PR #232), tagged `cosmos-v1.6.0-preview`, with release label **Developer Preview**. Version closeout evidence: `docs/verification/COSMOS-1.6-P7.06-VERSION-CLOSEOUT.md`. Binding post-closeout agreements: `docs/verification/COSMOS-1.6-POST-CLOSEOUT-AGREEMENTS.md`.

Cosmos 1.6 makes Cosmos the durable control plane around replaceable agent harnesses, gateways, models, and execution substrates. It does not rewrite the completed original phase roadmap or overwrite Cosmos 1.5.

Canonical version plan:
- `docs/versions/COSMOS-1.6.md`

Current boundary workstream:
- [x] P0.01 — Ratify the target architecture
- [x] P0.02 — Decide the next version/workstream
- [x] P0.03 — Establish the immutable 1.5 baseline archive and rollback contract
- [x] P0.04 — Complete upstream and license due diligence
- [x] P0.05 — Establish the product threat model
- [x] P0.06 — Fix success metrics and release vocabulary

**Workstream 0 status: COMPLETE**

Current integration-contract workstream:
- [x] P1.01 — Specify the Execution Stack Envelope
- [x] P1.02 — Specify the Harness Contract
- [x] P1.03 — Specify the Model-Gateway Contract
- [x] P1.04 — Specify the Effect Broker Contract
- [x] P1.05 — Build the conformance fixture format

**Workstream 1 status: COMPLETE**

Workstreams 1–7 are approved at plan level and remain ordered by the dependency spine in the canonical version plan. No Cosmos 1.6 core implementation has begun.

**P0.03 verification:** `docs/verification/COSMOS-1.6-P0.03-BASELINE-ARCHIVE.md`

**P0.04 verification:** `docs/verification/COSMOS-1.6-P0.04-UPSTREAM-DUE-DILIGENCE.md`

**P0.05 verification:** `docs/verification/COSMOS-1.6-P0.05-THREAT-MODEL.md`

**P0.06 verification:** `docs/verification/COSMOS-1.6-P0.06-RELEASE-ASSURANCE.md`

**P1.01 verification:** `docs/verification/COSMOS-1.6-P1.01-EXECUTION-STACK-ENVELOPE.md`

**P1.02 verification:** `docs/verification/COSMOS-1.6-P1.02-HARNESS-CONTRACT.md`

**P1.03 verification:** `docs/verification/COSMOS-1.6-P1.03-MODEL-GATEWAY-CONTRACT.md`

**P1.04 verification:** `docs/verification/COSMOS-1.6-P1.04-EFFECT-BROKER-CONTRACT.md`

**P1.05 verification:** `docs/verification/COSMOS-1.6-P1.05-CONFORMANCE-FIXTURE-FORMAT.md`

Current reference-integration workstream:
- [x] P2.01 — Pin and reproduce upstream DeepSeek Harness
- [x] P2.02 — Implement the Cosmos context plugin
- [x] P2.03 — Implement Task and session continuity mapping
- [x] P2.04 — Implement the Cosmos Effect Broker plugin
- [x] P2.05 — Implement evidence and route export
- [x] P2.06 — Certify the reference composition

**Workstream 2 status: COMPLETE**

**P2.01 verification:** `docs/verification/COSMOS-1.6-P2.01-DEEPSEEK-HARNESS-UPSTREAM.md`

**P2.02 verification:** `docs/verification/COSMOS-1.6-P2.02-DEEPSEEK-CONTEXT-PLUGIN.md`

**P2.03 verification:** `docs/verification/COSMOS-1.6-P2.03-DEEPSEEK-CONTINUITY.md`

**P2.04 verification:** `docs/verification/COSMOS-1.6-P2.04-DEEPSEEK-EFFECT-BROKER.md`

**P2.05 verification:** `docs/verification/COSMOS-1.6-P2.05-DEEPSEEK-EVIDENCE.md`

**P2.06 verification:** `docs/verification/COSMOS-1.6-P2.06-REFERENCE-COMPOSITION.md`

**P2.06 decomposition:** `integrations/deepseek-harness/presets/cosmos-reference/PLAN.md`

Current model-gateway workstream:
- [x] P3.01 — Implement the gateway adapter interface
- [x] P3.02 — Implement OpenRouter integration
- [x] P3.03 — Implement direct and enterprise gateway routes
- [x] P3.04 — Implement local-model runtime routes
- [x] P3.05 — Implement capability discovery and routing policy
- [x] P3.06 — Prove fallback and replacement integrity

**Workstream 3 status: COMPLETE**

**P3.01 verification:** `docs/verification/COSMOS-1.6-P3.01-GATEWAY-ADAPTER-INTERFACE.md`

**P3.02 verification:** `docs/verification/COSMOS-1.6-P3.02-OPENROUTER-INTEGRATION.md`

**P3.03 verification:** `docs/verification/COSMOS-1.6-P3.03-DIRECT-AND-ENTERPRISE-GATEWAYS.md`

**P3.04 verification:** `docs/verification/COSMOS-1.6-P3.04-LOCAL-RUNTIME-ROUTES.md`

**P3.05 verification:** `docs/verification/COSMOS-1.6-P3.05-ROUTING-POLICY.md` (shared `routing/` package extracted; 5 adapters call `evaluateCandidates`; 13 new vitest tests; 0 behavior change)

**P3.06 verification:** `docs/verification/COSMOS-1.6-P3.06-FALLBACK-AND-REPLACEMENT.md` (FallbackCoordinator in routing package; exact-once effect fence; verifier independence; unbroken receipt lineage; 10 new pytest tests; 6 conformance fixtures)

Current external-harness workstream:
- [x] P4.01 — Build the Claude Code / Free Claude Code profile
- [x] P4.02 — Build the Codex profile
- [x] P4.03 — Build a third independent harness profile
- [x] P4.04 — Build the external-harness enforcement bridge
- [x] P4.05 — Run cross-harness equivalence and handoff proof

**P4.01 verification:** `docs/verification/COSMOS-1.6-P4.01-CLAUDE-CODE-PROFILE.md` (profile package `@cosmos-ai/harness-claude-code@0.1.0`; distinct support verdicts; honest labeling for Free Claude Code non-Claude proxy; CLAUDE.local.md managed memory doorway; HC-009/HC-010/HC-078 compliance; 14 vitest tests; 8 python tests)

**P4.02 verification:** `docs/verification/COSMOS-1.6-P4.02-CODEX-PROFILE.md` (profile package `@cosmos-ai/harness-codex@0.1.0`; cross-harness continuation verified across Claude Code and DeepSeek predecessors; distinct surface support verdicts for app_server, exec_json, raw_interactive_cli; CODEX.md managed memory doorway; HC-009/HC-010/HC-078 compliance; 14 vitest tests; 7 python tests)

**P4.03 verification:** `docs/verification/COSMOS-1.6-P4.03-OPENCODE-PROFILE.md` (profile package `@cosmos-ai/harness-opencode@0.1.0`; universal conformance gate verified with zero semantic contract mutations; distinct surface support verdicts for acp_server, cli_headless, cli_interactive; OPENCODE.md managed memory doorway; HC-009/HC-010/HC-078 compliance; 14 vitest tests; 7 python tests; 5/5 conformance cases)

**P4.04 verification:** `docs/verification/COSMOS-1.6-P4.04-EFFECT-BRIDGE.md` (bridge package `@cosmos-ai/harness-effect-bridge@0.1.0`; exclusive effect broker mediation; verification gate verified: deliberately noncompliant models cannot write, execute, access network, or use credentials outside envelope; 19 vitest tests; 7 python tests; 5 empirical fixtures)

**P4.05 verification:** `docs/verification/COSMOS-1.6-P4.05-CROSS-HARNESS-EQUIVALENCE.md` (matrix package `@cosmos-ai/harness-matrix@0.1.0`; all 5 invariants verified across DeepSeek Reference Kernel, Claude Code, OpenAI Codex, and OpenCode; unbroken 4-stage handoff proof without hidden prose handoff; strict HC-077 metrics separation; 34 matrix vitest tests + 230 full vitest tests; 9 python matrix tests + 197 python regression tests; Workstream 4 is COMPLETE)

Workstream 4 is COMPLETE.

Current enterprise workstream:
- [x] P5.01 — Implement identity, tenancy, and policy administration
- [x] P5.02 — Implement secret and key management
- [x] P5.03 — Harden sandbox, network, and data boundaries
- [x] P5.04 — Build tamper-evident audit and compliance export
- [x] P5.05 — Prove durability, backup, and disaster recovery
- [x] P5.06 — Secure the software supply chain

**P5.06 verification:** `docs/verification/COSMOS-1.6-P5.06-SUPPLY-CHAIN-SECURITY.md` (package `@cosmos-ai/enterprise-supply-chain@0.1.0`; SPDX 2.3 SBOM generation with deterministic output ordering; SHA-256/384/512 checksums + Ed25519/RSA-SHA256 signatures with tamper detection; approved/restricted/prohibited license enforcement; vulnerability detection-to-remediation lifecycle with SLA enforcement (1h/24h/72h/168h); 30 vitest tests + 128 full enterprise vitest tests; 244 full regression tests; 6 empirical fixtures)

**Current next Task:** None — Workstream 5 complete.

**P5.01 verification:** `docs/verification/COSMOS-1.6-P5.01-IDENTITY-TENANCY-POLICY.md` (packages `@cosmos-ai/enterprise-identity@0.1.0` and `@cosmos-ai/enterprise-policy@0.1.0`; fail-closed cross-tenant access denial; fail-closed privilege escalation denial; scoped agent delegation lifecycle; tamper-evident SHA-256 hash-chained audit logging; standalone single-user preservation; 32 enterprise vitest tests; 9 python integration tests; 206 full regression tests)

**P5.02 verification:** `docs/verification/COSMOS-1.6-P5.02-SECRET-KEY-MANAGEMENT.md` (package `@cosmos-ai/enterprise-secrets@0.1.0`; pluggable secret manager adapters for Local AES-GCM and HashiCorp Vault; time-bounded ephemeral lease issuance; customer-managed key CMEK envelope encryption; zero-downtime rotation and instant revocation; automated secret scanning finds 0 persisted secrets; independent rollback unit removal; 16 vitest tests + 48 full enterprise vitest tests; 9 python integration tests; 215 full regression tests)

**P5.03 verification:** `docs/verification/COSMOS-1.6-P5.03-SANDBOX-AND-BOUNDARIES.md` (package `@cosmos-ai/enterprise-execution@0.1.0`; isolated execution sandbox engine; filesystem jail containment; network egress policy and SSRF/DNS rebinding defense; subprocess control and resource exhaustion quotas; multi-tenant workspace partition enforcement; all 8 negative test vectors fail-closed: escape, traversal, symlink, redirect, DNS/SSRF, subprocess, resource-exhaustion, cross-tenant; backend disablement fail-closed rollback unit; 20 vitest tests + 68 full enterprise vitest tests; 9 python integration tests; 224 full regression tests)

**P5.04 verification:** `docs/verification/COSMOS-1.6-P5.04-AUDIT-AND-COMPLIANCE.md` (package `@cosmos-ai/enterprise-audit@0.1.0`; append-only cryptographic hash-chained audit engine; Ed25519 digital signatures; all 4 negative integrity vectors verified: tampering, omission, reordering, duplicate event; pluggable export adapters for Local NDJSON, RFC 5424 Syslog, Cloud SIEM; automated reconciliation engine proving 1-to-1 match against Cosmos evidence; independent export adapter rollback unit; 16 vitest tests + 84 full enterprise vitest tests; 10 python integration tests; 234 full regression tests)

**P5.05 verification:** `docs/verification/COSMOS-1.6-P5.05-DURABILITY-AND-RECOVERY.md` (package `@cosmos-ai/enterprise-durability@0.1.0`; three deployment tiers with standby promotion; cryptographically sealed snapshot manifests with per-component SHA-256 Merkle digests; pre-restore integrity verification and fail-closed corrupted-snapshot rejection; point-in-time recovery; strictly monotonic fencing-token split-brain defense with duplicate-effect prevention; all 4 failure drills prove RPO ≤ 5s and RTO ≤ 30s with zero false completion; deployment templates for Kubernetes StatefulSet and Terraform cross-region HA; independent topology rollback unit; 14 vitest tests + 98 full enterprise vitest tests; 10 python integration tests; 244 full regression tests)

**Reconciliation note (2026-09-07):** the detours above closed at **P5.06**, which is COMPLETE (verification above). A stale "Current next Task: P5.06" marker that previously appeared here was removed in the 1.6.x state-reconciliation pass; workstreams 6–7 are recorded below.

### Approved detour (2026-09-05) — autonomous continuation capability

Between P5.05 and P5.06, the owner approved a short detour to implement the Autonomous Continuation & Event-Driven Execution Specification. Record: `docs/verification/COSMOS-1.6-AUTONOMY-CONTINUATION-RECONCILIATION.md` (spec registered verbatim at `docs/verification/COSMOS-1.6-AUTONOMY-CONTINUATION-SPEC.md`). Delivered: durable task-state extension (`failed`, `verification_required`, `verification_failed`, `repairing`, `deferred`, `human_required`) with authorized `depends_on` edges and additive migration; deterministic `ContinuationEngine` (`runtime/cosmos_runtime/continuation.py`) deriving continue/repair/defer/escalate/finish from store truth with admission-style bounded non-progress protection; `continuation` CLI query surface; 16-test scenario suite covering spec §35 scenarios A–J. Verification: `docs/verification/COSMOS-1.6-AUTONOMY-CONTINUATION-VERIFICATION.md` — 16/16 scenario tests pass, controlled ST-2 checks 8/8 pass, `tests/` full regression 244/244 pass, `runtime/tests` failure set identical to the stash-verified pre-change baseline (documented frozen-1.5 Windows SQLite-handle cleanup limitation, unchanged). Roadmap continuation ordering is unchanged: entering new phases or unapproved scope remains owner-gated per Execution Protocol §9. Detour closed; work resumes at **P5.06**.

### Approved detour 2 (2026-09-05) — observable work / progress visibility amendment

Immediately after detour 1 and still before P5.06, the owner approved the Observable Work Amendment: when executing work with a meaningful plan, agents must expose the real plan and its live state (not started / in progress / completed / blocked-failed) using the best mechanism the host environment provides, keeping the representation synchronized with reality, proportionate to the work, and never dependent on a presentation capability. Architectural home determined by inspection: canonical procedure added as §4 of `skills-local/subatomic-planning/SKILL.md` (which already owns adaptive execution tracking); governing behavior added as §15 of `docs/EXECUTION-PROTOCOL.md`. Amendment preserved verbatim at `docs/verification/COSMOS-OBSERVABLE-WORK-AMENDMENT-SPEC.md`; implementation record and requirement-coverage mapping at `docs/verification/COSMOS-OBSERVABLE-WORK-IMPLEMENTATION.md`. Documentation-only change: no runtime code, tests, generated tool doors, or dependencies touched. Detour closed; work resumes at **P5.06**.

### Workstream 6 — Integrated product experience (CLOSED)

Tasks P6.01–P6.05 are COMPLETE: Studio surface, model/harness selection experience, approval/recovery UX, and team/enterprise administration. Canonical task records with per-task verification status live in `docs/versions/COSMOS-1.6.md` (Workstream 6); representative verification: `docs/verification/COSMOS-1.6-P6.04-APPROVAL-RECOVERY-UX.md`, `docs/verification/COSMOS-1.6-P6.05-TEAM-ENTERPRISE-ADMIN.md`.

### Workstream 7 — Benchmark, beta, pricing, review, launch (CLOSED)

Tasks P7.01–P7.06 are COMPLETE: harness/model matrix benchmark certification, dogfooding, design-partner beta, packaging/pricing approval, independent security review, and the launch readiness gate. Verification: `docs/verification/COSMOS-1.6-P7.01-*.md` through `docs/verification/COSMOS-1.6-P7.06-*.md`.

### Version closeout

Cosmos 1.6 closed on 2026-09-06 at commit `81596bb` (PR #232), tagged `cosmos-v1.6.0-preview`, release label **Developer Preview**. Closeout evidence: `docs/verification/COSMOS-1.6-P7.06-VERSION-CLOSEOUT.md`. All seven workstreams (P0–P7) are COMPLETE. The GA gate conditions in the post-closeout agreements remain the binding path from Developer Preview to General Availability.

## Post-roadmap version work — Cosmos 1.6.x — Productization & Visibility

**Status: IN PROGRESS**

The owner approved the Cosmos 1.6.x Productization & Visibility workstream on 2026-09-07. Purpose: make the already-implemented Cosmos architecture visible, attributable, and empirically usable — without changing the frozen Cosmos 1.5 core, the closed 1.6 architecture contracts, or any post-closeout agreement. All additions are additive and outside frozen paths. The strategic driver, recorded by the owner: Cosmos must become legible before the market attributes its value to the models riding on it; every value event the runtime already records (denied rogue effects, corrected claims, excluded stale facts, recalled failed approaches) must be surfaceable and attributable to Cosmos.

Canonical workstream plan:
- `docs/versions/COSMOS-1.6.x-PRODUCTIZATION.md`

Current state-reconciliation workstream:
- [x] PV-A1 — Reconcile canonical status documents and record this workstream
- [x] PV-A2 — File architecture candidates AC-034–AC-040 and preserve source conversations
- [x] PV-A3 — Record evidence-integrity addenda for P7.03 and P7.05

**Current work:** owner-approved enterprise visibility refinement (2026-09-08), beginning with PV-F2.2 reveal control, truthful metrics and the local web-first Control Center/Observatory shell. Live subatomic state: `docs/versions/COSMOS-1.6.x-VISIBILITY-EXECUTION.md`. Audit/specification: `docs/audits/2026-09-08-ENTERPRISE-VISIBILITY-REVIEW.md` (approval recorded in the active version plan).

**Current next Task:** per the live tracker, V1–V6 local implementation is complete (158 visibility tests + 7 subtests green; enterprise local-readiness 50/50). T4.4 scale/recovery acceptance is done (real fix: p95 first-page query well under 1s). Outstanding: T5.4 human-comprehension half (requires a real operator study — `docs/operations/T6.3-PILOT-PROGRAM-EVIDENCE.md`) and T6.1–T6.4 operational execution (blocked on authorized environments + owner; plans/registers created, every operational condition marked NOT SATISFIED, no pilot pre-population). PV-F1, PV-F2.1 and PV-G1 are merged to `main` (the predecessor `feat/workstream-f` and `fix/visibility-foundation` branches are fully absorbed — 21 and 19 commits behind `main` respectively, with nothing unmerged). Original A–D PRs #235–#246 are merged, but the audit identified incomplete PV-C5 attribution and PV-B4 runtime integration gates; historical closeout is preserved with explicit qualifications, not treated as enterprise proof.

Subsequent workstreams (approved at plan level, decomposed in the canonical plan):
- Workstream B — verified Class B repairs (gateway live timestamps; durable Studio effect log; Studio identity boundary; Studio effect-boundary routing)
- Workstream C — Delta-first visibility (read-only Cosmos Delta projection contract; `cosmos delta`/`cosmos report` CLI; read-only web Control Center with the Delta dashboard; cross-harness continuity flagship demo; actor contribution and model-performance report). End-state: unified web + desktop from one codebase.
- Workstream D — epistemic integrity MVP (failed-hypothesis memory; evidence classes A–D; decision lineage projection; Reliability Delta metric surface)
- Workstream H — Cosmos Hygiene & Continuous Certification (`cosmos.certification/1` contract; append-only hash-chained certification ledger; AST/import dependency-invalidation engine; `cosmos hygiene` runner; Control Center integration; subatomic remediation packet generator & 3-attempt convergence loop guardrail). Specification: `spec/hygiene/COSMOS-CERTIFICATION-CONTRACT.md`.

## ACTIVE PROGRAM — Assurance Kernel (audit & enforcement), started 2026-09-16

**Status: IN PROGRESS — this is the current line of work.** Approved by the operator in session 2026-09-16 (attestation: `governance/decisions/DEC-2026-0916-08.md`).

Every change after 2026-09-16 traces to this program. Start any audit, resume, or cold handoff here:
- Canonical program (audit findings, decisions D1–D26, workstreams, recurrence-prevention rule R-0): `docs/plans/2026-09-16-ASSURANCE-KERNEL-PROGRAM.md`
- Operator requirement specs (verbatim, hashed): `docs/specs/2026-09-16/MANIFEST.md`
- Live execution tracker (current and next task): `docs/plans/2026-09-16-ASSURANCE-KERNEL-TRACKER.md`
- Decision records: `governance/decisions/README.md`

Sequence: W0 (governance bootstrap) → W1a (enforcement prerequisites) → W0.5 (bootstrap enforcement spine, detect mode first) → W1b → W2 kernel → W3 detection & harness integration → W4 certification → W5 investigation & tool governance → W6 assurance hardening → W7 Observatory → W8 2.0 integration & launch.

Merge rule until `main` is fully green (DEC-2026-0916-11, ratchet): a PR may not introduce new test failures relative to `main`. Pre-existing failure on `main` at this point: `test_cosmos15_claude_door.test_connect_exposes_current_cosmos_world_without_changing_claude_tools`. Approved-but-uncommitted work from before 2026-09-16 is preserved on branch `preserve/2026-09-16-working-tree` and lands via PR #261 once green.

**Current next Task:** see `docs/plans/2026-09-16-ASSURANCE-KERNEL-TRACKER.md`

## Roadmap rule

Phase objectives are stable anchors. They may be refined by approved decisions, but implementation tasks must not silently narrow, expand, or replace the approved phase purpose.

Every phase must be decomposed into subatomic, reviewable tasks before execution begins.
