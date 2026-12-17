# Cosmos 1.6 P2.05 — DeepSeek Harness Evidence Export Verification

**Task:** P2.05 — Implement evidence and route export

**Verdict:** COMPLETE

**Date:** 2026-09-04

The additive `@cosmos-ai/dsh-evidence@0.1.0` package joins the P2.03 acknowledged event barrier, P2.04 reconciliation lineage, live DeepSeek route-attempt observations, authenticated Artifact handles, and independent verification inputs into one replayable export. The Cosmos recorder validates and atomically registers canonical Event/Artifact wrappers, operational evidence, source mappings, payloads, and a tamper-evident audit manifest. Harness logs and model output never become Cosmos authority merely because they were observed.

## Live capture and authority boundary

`DeepSeekEvidenceReplaySource` binds one DeepSeek Agent and exact session. Its prepended `llm/stream` observer durably stages a bounded attempt before downstream dispatch, records all stream terminal paths, enforces contiguous fallback ordering, and represents provider, model, gateway, acceptance, retention, and training facts as unknown unless an authenticated authority supplies them. Raw prompts, messages, responses, tool arguments/results, credentials, and private reasoning are never serialized. Opaque route metadata is value-scanned against request content so a hostile callback cannot smuggle a prompt, substring, or digest-shaped request value into evidence.

The source takes an atomic two-barrier continuity cut and rejects session substitution, active-stream overlap, mapping drift, event gaps, and replay. Accepted cuts advance the external receipt, manifest, graph, and event heads, then retire only the exported route/effect/artifact/verifier state so long-lived Agents remain bounded. Failed certification preflight leaves staged evidence repairable.

## Durability and reconstruction

The live source persists through a two-slot, monotonically generated, digest-validated journal. Each update is synced before it becomes visible in memory. A torn write, missing established slot, ambiguous persistence result, or conflicting journal generation fences the source. An exclusive lease prevents two source instances from writing one Agent store; stale leases are never automatically reclaimed through a liveness guess and require explicit token-bound operator recovery.

The separate-process SQLite recorder uses full synchronous WAL, compare-and-swap graph heads, exact replay, source-collision poisoning, and one atomic registration transaction. Cold reconstruction requires caller-held receipt and manifest roots, authenticates the complete predecessor-manifest chain, traverses only the registered tenant/World/export closure, and rechecks exact request-owned canonical, evidence, registered-record, and source-mapping sets. Deletion, insertion, substitution, reordering, splicing, payload mutation, and wrapper mutation fail closed.

Artifacts require a deployment-key HMAC export attestation bound to the handle, content digest, and export policy. Text and JSON bytes are strictly decoded and scanned for private-reasoning and secret markers before source admission. The attestation key is never persisted.

## Certification boundary

P2.05 can prove evidence completeness only when the composition supplies a trusted certification authority. The gate requires authenticated gateway/provider claims, complete gateway/provider/model/configuration/request facts, accepted completed terminal attempts, complete fallback lineage, exact reconciled tool-call coverage, resolved effect evidence and Artifacts, and passed independent verification bound to the execution and audit subjects. Self-labelled route authority, same-Actor verification, unrelated verifier input, indeterminate effects, and unresolved evidence cannot certify.

This is a component gate, not yet composition certification. P2.06 owns preset assembly, checkpoint/result ordering, complete execution-stack conformance, security-negative testing, and the cold-replacement certificate. P3 remains the owner of production gateway dispatch and canonical Model Route Receipts.

## Verification results

The context, continuity, effects, and evidence packages were overlaid into a pristine checkout of DeepSeek Harness commit `d347e703908d0406b7a7ef80e3a0e594d86b2215`. The native ToolRuntime suite passed 390 tests across 12 files. The combined plugin suite passed 147 tests across 16 files, including 41 evidence-package tests, and all four TypeScript project graphs built cleanly. Cleanup restored the pinned checkout to a pristine state.

The focused recorder/process suite passed 27 tests. The complete Cosmos 1.6 suite passed 95 tests. The frozen Cosmos 1.5 release archive independently passed at tag `cosmos-v1.5.0`, release commit `9a2d9df2325048dbe91bd12b2efd5800112617ea`, and source archive SHA-256 `5a1c29c84e91aa26b606651aec3ae8f5b28f21e5212f4b28ee5a1349c8a159bb`.

Independent adversarial review initially returned NO-GO findings across export scope, audit closure, Artifact authenticity/privacy, effect lineage, route semantics, live capture, crash recovery, concurrent ownership, incremental continuity, certification authority, bounded retention, and Windows durability. Each finding received a reproducible regression test and was retested. The final recorder/wire and production live-source verdicts are GO with no unresolved P0/P1 findings.

Machine-readable evidence is recorded in `docs/verification/evidence/deepseek-harness-p2.05-evidence.json`.

P2.05 is complete. P2.06 is the only next approved Task.
