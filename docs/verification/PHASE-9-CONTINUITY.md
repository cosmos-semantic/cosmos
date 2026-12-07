# Phase 9 Self-Hosted Continuity Proof

**Task:** P9.07 — Prove interruption, resume, model replacement, and multi-worker continuity in the self-hosted world  
**Executable reference:** `tools/reference_self_hosting_continuity.py`  
**Tests:** `runtime/tests/test_self_hosting_continuity.py`

P9.07 exercises the actual P9.03 self-hosting environment through the settled Phase 7 resilience components.

The proof persists an execution episode and checkpoint to SQLite, reconstructs the complete `SelfHostingRuntime` over the same durable store, and proves the episode/checkpoint survive process/service replacement. Resume succeeds only when the checkpoint ContextBundle revision and Capability Envelope revision remain current.

A context-revision mismatch returns `allowed = false` with `requires_rebind = true`. A capability-revision mismatch returns `allowed = false` with `requires_reauthorization = true`. Neither stale condition silently resumes.

Two distinct deterministic model adapters from different provider/model profiles receive the same durable RuntimeInput and ContextBundle. Their model identity changes; the project state does not.

Two concurrent WorkerContexts carry separate episode/context/capability state and are deep-copy isolated by the existing ConcurrentWorkerPool.

Finally, the existing EffectLedger executes a protected operation twice under the same idempotency key and performs the material operation exactly once. The second call reuses the durable completed receipt.

P9.07 passes only when restart recovery succeeds, stale context/authority fail closed, model replacement preserves durable context, workers remain isolated, duplicate protected effects = 0, and all lower-phase regressions remain green.
