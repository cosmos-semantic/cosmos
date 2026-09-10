# Cosmos 1.6 P2.03 — DeepSeek Harness Continuity Verification

**Task:** P2.03 — Implement Task and session continuity mapping

**Verdict:** COMPLETE

**Date:** 2026-09-04

The additive `@cosmos-ai/dsh-continuity@0.1.0` plugin maps DeepSeek Harness sessions and committed native events to Cosmos-owned World, Task, Session, Episode, Invocation, mapping, event-chain, and checkpoint identities. The Harness append-only log remains reconstructable native state and a verified resume hint; it is never canonical Cosmos World state.

## Admission and identity boundary

The plugin is Agent-scoped and admits attach, resume/replacement, or fork requests during DeepSeek's awaited unpublished Agent setup. No Agent becomes executable until Cosmos returns a closed, content-addressed receipt whose request, operation, identity, mapping revision, Harness locator, and lineage match the request. Rejection, malformed data, changed identity, reused Invocation identity, or missing active mapping fails setup closed.

The live continuity service supplies P2.02's exact Task/Episode context-binding projection. The immutable native Session header remains only a standalone P2.02 fallback. Stop, crash, process restart, model swap, and Harness restart preserve the Task and Session while creating a new Invocation with an explicit predecessor. Fork admission requires a distinct child Invocation and explicit parent mapping; the adversarial oracle separately proves isolated child workspace and acyclic lineage requirements.

Admission carries only field-specific Cosmos object references, revisions, and digests. Free-form or generic URI-shaped data is rejected even in nominal `*_ref` fields; portable artifact, evidence, effect, message, and input references must be content-addressed Cosmos handles. The trusted control plane remains responsible for resolving every accepted handle to an existing object of the declared kind. Credentials remain environment-only. Raw prompts, transcripts, model output, tool arguments, private reasoning, and unrestricted message bodies are forbidden from continuity records.

## Event and checkpoint boundary

DeepSeek `session/event` is a synchronous post-native-commit observation, so the plugin immediately advances an O(1)-per-event native prefix and normalizes the event into a privacy-bounded envelope. Native history is hashed once at setup rather than rematerialized at barriers. Cold recovery rejects overlong histories before snapshotting, bounds every historical event before canonical hashing, and caps cumulative recovery bytes. The exported envelope retains typed payload digest, time, source sequence, bounded causation, and an Invocation-bound rolling digest, but never the raw payload or unknown event-type text. Exact replay deduplicates and a conflicting sequence poisons the chain fail closed. Structural and aggregate byte limits are enforced before canonical payload materialization.

Invocation-local sequence zero is independent from DeepSeek's native sequence. A resumed or replacement Invocation can therefore begin at native sequence N, reference predecessor-native events without re-owning them, and continue a new Cosmos event chain. Recovery accepts only an integrity-protected acknowledged prefix bound to the exact World, Task, Session, Episode, Invocation, Harness, adapter, and native Session locator.

DeepSeek awaits all `session/flush` listeners in parallel; listener order cannot certify native persistence. The continuity service therefore owns one explicit checkpoint method that performs, in order:

1. the native Session store flush and proof that a durability listener participated;
2. exact acknowledgement of the complete pending Cosmos event batch; and
3. one content-addressed control-plane request for atomic checkpoint and mapping transition.

The caller can build the checkpoint only from the barrier minted after steps 1 and 2. A missing native flush, event gap, cursor mismatch, pending or indeterminate effect, stale mapping, malformed checkpoint, or failed atomic call rejects. An explicit control-plane rejection restores the prior active mapping; an ambiguous transport failure or malformed accepted receipt fences the Invocation for reconciliation. An accepted checkpoint receipt must preserve every live identity, Harness, context, capability, workspace, lineage, and native-prefix binding.

## Verification results

The executable admission oracle validated 15 cases: five lifecycle replacements, one valid fork, and nine adversarial cases covering hidden prose, checkpoint tampering, stale context, changed capability/workspace, live predecessor, indeterminate effect, conflicting IDs, invalid fork lineage, and scope widening. All accepted replacements retained one Task and minted a new Invocation; every rejected case dispatched zero effects.

The context and continuity packages were overlaid into a pristine checkout of DeepSeek Harness commit `d347e703908d0406b7a7ef80e3a0e594d86b2215`. The native suite passed 65 tests across 9 files, both TypeScript project graphs built cleanly, and the overlay was removed with tracked upstream source unchanged. A separate-process SQLite proof passed five tests, including three abrupt fault points. The focused Cosmos 1.6 suite passed 55 tests. The frozen Cosmos 1.5 archive independently verified at tag `cosmos-v1.5.0` and release commit `9a2d9df2325048dbe91bd12b2efd5800112617ea`.

Machine-readable evidence is recorded in `docs/verification/evidence/deepseek-harness-p2.03-continuity.json`.

P2.03 is complete. P2.04 is the only next approved Task. Protected-effect authorization, dispatch, lease/idempotency enforcement, and ambiguity reconciliation remain P2.04 responsibilities. Full Artifact/Evidence and route export remain P2.05 responsibilities. The reference integration therefore remains Experimental and read-only for assurance purposes.
