# Cosmos Harness Contract

**Contract:** `cosmos.harness/1`

**Introduced:** Cosmos 1.6

Normative terms **MUST**, **MUST NOT**, **SHOULD**, and **MAY** are used as described by RFC 2119/8174.

## Purpose and boundary

This contract governs one replaceable adapter between the Cosmos Control Plane and an agent harness. It covers objective intake, ContextBundle delivery, descriptive tool presentation, normalized events, effect proposal/result exchange, cancellation, checkpoints, resume/replacement, result handoff, and normalized errors.

The harness owns only its ephemeral reasoning loop, turn handling, model-facing schemas, subagent scheduling, UI ergonomics, and reconstructable session state. Cosmos remains authoritative for World, Task, context binding, capability, approvals, continuity, effects, evidence, verification, completion, and learning.

This contract references but does not redefine the Execution Stack Envelope, model-gateway dispatch, Effect Broker authorization/execution, or conformance package format.

## Core records

### HarnessDescriptor

Declares exact harness/adapter versions, supported contract versions, deployment profile, interactive/headless modes, modalities, structured output, maximum input/concurrency, known limitations, and experimental features. Its assurance fields are:

- `event_fidelity`: `terminal_only | committed_items | full_lifecycle`;
- `event_replay_support`: boolean;
- `effect_mediation_mode`: `none | advisory | isolated_workspace | exclusive_broker`;
- `checkpoint_modes[]`: `none | evidence_only | native_continuation | portable_replay`;
- `resume_modes[]`: `none | same_process | same_harness | cross_version | cross_harness`;
- `cancellation_strength`: `request_only | cooperative | process_tree_confirmed | substrate_confirmed`.

### HarnessStartRequest and HarnessStartReceipt

The request binds contract/request/invocation identity to World, Task, Episode, Execution Stack Envelope, objective/digest, ContextBundle/digest, Binding Record, context revision, Capability Envelope/digest/revision, completion/evidence criteria, workspace handle, limits, tool descriptors, and optional checkpoint.

The receipt records acceptance, negotiated contract/descriptor digest, opaque upstream session locator, accepted time, and normalized error. Acceptance proves adapter ownership only; it does not prove model execution began.

### HarnessCheckpoint

A checkpoint binds World/Task/Episode/invocation/envelope, harness/adapter identities, last committed event sequence and chain digest, context/capability identities and source revisions, workspace revision, performed and pending effects, pending input, child invocation references, continuation mode, time, digest, and optional attestation. An upstream locator is opaque and optional.

Continuation mode is `portable_replay`, `same_harness_only`, `evidence_only`, or `non_resumable`.

### HarnessResult

The result records invocation, `succeeded | failed | cancelled | suspended | lost`, bounded final/structured output, terminal sequence, Artifact/Evidence/PerformedEffect/child references, outstanding effects, checkpoint, usage observation, normalized error, end time, and content digest. `succeeded` remains an untrusted harness claim until Cosmos independently verifies Task completion.

## Normative requirements

### Negotiation and authority

- **HC-001:** Every message and durable contract record MUST carry a contract version.
- **HC-002:** The adapter MUST negotiate a mutually supported version before accepting work.
- **HC-003:** A missing required feature MUST fail closed; silent downgrade is forbidden.
- **HC-004:** The exact negotiated descriptor/digest MUST be referenced by the Execution Stack Envelope.
- **HC-005:** Harness-specific fields MUST remain in a namespaced extension and MUST NOT change canonical semantics.
- **HC-006:** Upstream session/thread IDs MUST remain opaque external locators, never Cosmos Task/continuity IDs.
- **HC-007:** Harness logs, transcripts, memories, goals, plans, and native checkpoints MUST NOT become canonical World state.
- **HC-008:** Exact harness/adapter versions MUST be inspectable; a version/configuration change invalidates prior stack assurance.
- **HC-009:** Auto-loaded instructions, memories, plugins, skills, hooks, and configuration MUST be enumerated and digested or the profile is Experimental.
- **HC-010:** Credentials, secret values, private reasoning, and unrestricted transcripts MUST NOT appear in contract records.

### Intake and context

- **HC-011:** Start MUST be idempotent on World, Task, Episode, and request identity.
- **HC-012:** An identical repeated request MUST return the same invocation or a deterministic duplicate receipt.
- **HC-013:** Reusing a request ID with different content MUST fail with `contract.idempotency_conflict`.
- **HC-014:** The adapter MUST verify identity, digest, and revision bindings before execution.
- **HC-015:** The objective MUST be delivered without substitution by an adapter persona or plan.
- **HC-016:** Only the supplied ContextBundle and explicitly recorded harness-operational material MAY be task context.
- **HC-017:** Additional loaded material MUST be disclosed and gains no authority from being loaded.
- **HC-018:** Failed/incomplete context binding MUST prevent invocation start.
- **HC-019:** Context delivery MUST preserve source references and Binding Record traceability.
- **HC-020:** A ContextBundle is a derived immutable projection; the harness MUST NOT mutate it in place.

### Capability and tools

- **HC-021:** Capability presentation is descriptive and MUST NOT be treated as authorization.
- **HC-022:** Tool visibility, model/harness identity, roles, prompts, memories, and provider identity MUST NOT grant authority.
- **HC-023:** Every material tool in a Certified profile MUST resolve through the Effect Broker or remain inside a disposable isolated workspace whose promotion is separately brokered.
- **HC-024:** Native bypass tools MUST be disabled/isolated or the profile is Experimental and read-only.
- **HC-025:** Tool descriptors MUST bind stable identity to normalized action/resource parameters, schema, and evidence obligations.
- **HC-026:** Every tool call MUST receive a stable request ID before authorization.
- **HC-027:** Unknown tools, malformed parameters, missing resource identity, and ambiguous schemas MUST be rejected.
- **HC-028:** Effect results MUST return through their matching request identity and MUST NOT be fabricated/substituted.
- **HC-029:** Raw credentials MUST never be ordinary context or tool metadata.

### Event protocol

- **HC-030:** Every normalized event MUST bind version, ID, contiguous sequence, type, occurrence/observation times, World/Task/Episode/invocation/correlation, source identity, typed-payload digest, sensitivity class, and optional causation/upstream references.
- **HC-031:** Normalized sequence MUST be monotonic and contiguous per invocation.
- **HC-032:** Delivery MAY be at least once, but event ID/payload digest MUST be stable for deduplication.
- **HC-033:** The adapter owns normalization when upstream ordering/identity is insufficient.
- **HC-034:** Gaps, conflicting duplicates, malformed committed events, or invalid causation MUST suspend ingestion for replay/reconciliation.
- **HC-035:** Unknown upstream events MUST remain namespaced observations or explicit unsupported events; they MUST NOT silently mutate canonical state.
- **HC-036:** Deltas MAY be ephemeral; committed messages/effects/input waits/checkpoints/errors/terminal events MUST be replayable.
- **HC-037:** Event time MUST NOT be ordering authority; normalized sequence is.
- **HC-038:** A terminal event MUST declare the last committed sequence.
- **HC-039:** No new source event may be created after the terminal barrier; only late delivery of an earlier-numbered event is allowed.
- **HC-040:** Harness events are observations and MUST be validated before Task, capability, effect, or completion changes.

Minimum event types are `harness.invocation.accepted`, `started`, `turn.started`, `output.delta`, `message.committed`, `effect.proposed`, `effect.result_consumed`, `input.required`, `worker.started`, `worker.completed`, `checkpoint.ready`, `invocation.suspended`, `cancellation.accepted`, `invocation.cancelled`, `invocation.succeeded`, `invocation.failed`, and `invocation.lost`.

### Cancellation and deadlines

- **HC-041:** Cancellation MUST be an idempotent request/acknowledgment/quiescence protocol.
- **HC-042:** `cancellation.accepted` proves receipt only, not stopped execution.
- **HC-043:** Cosmos MUST revoke/narrow further effect access immediately when cancellation begins.
- **HC-044:** The adapter MUST stop the main loop, child workers, background work, processes, and pending dispatches.
- **HC-045:** `cancelled` MUST require proof that owned work can emit no new effects.
- **HC-046:** Unproven quiescence at deadline MUST produce `lost`/`cancellation.unconfirmed`, containment, and reconciliation.
- **HC-047:** Effects proposed after cancellation begins MUST be denied and evidenced.
- **HC-048:** Repeated cancellation MUST NOT duplicate terminal events or containment.
- **HC-049:** Timeout MUST use the same quiescence rules; a timed-out future or disconnected stream is not stopped work.
- **HC-050:** Cancelling an invocation MUST NOT automatically cancel its durable Task.

### Checkpoints

- **HC-051:** A checkpoint MUST be Cosmos-owned durable evidence, not merely an upstream ID or file rewind.
- **HC-052:** It MUST commit only at a semantic barrier after all declared events are durable.
- **HC-053:** Unresolved effects MUST be recorded `indeterminate` and block automatic replay.
- **HC-054:** Native continuation state MUST be an opaque locator with integrity/revision metadata.
- **HC-055:** Checkpoint persistence MUST be atomic and integrity-protected.
- **HC-056:** Harness readiness MUST NOT become a saved Cosmos checkpoint until Cosmos validates and persists it.
- **HC-057:** Checkpoints MUST exclude credentials, unrestricted transcripts, and private reasoning.
- **HC-058:** A failed checkpoint MUST leave the previous durable checkpoint intact.
- **HC-059:** Certified adapters MUST support portable Cosmos replay at declared turn/effect barriers.
- **HC-060:** File rewind MUST NOT be represented as a complete Cosmos checkpoint without full effect/dependency coverage.

### Resume and replacement

- **HC-061:** Resume MUST create a new invocation linked to its checkpoint/predecessor.
- **HC-062:** Cosmos MUST validate checkpoint schema/version/digest and World/Task/Episode binding.
- **HC-063:** The predecessor MUST be quiescent or contained before replacement begins.
- **HC-064:** Cosmos MUST reevaluate context currentness and rebind when required.
- **HC-065:** Cosmos MUST derive a fresh Capability Envelope; equal revision text does not waive revocation/currentness.
- **HC-066:** Every indeterminate protected effect MUST reconcile before replay.
- **HC-067:** Workspace revision change MUST reconcile, rebase/migrate, or fail closed.
- **HC-068:** Native resume is only an optimization after its history/session revision matches the checkpoint.
- **HC-069:** If native continuation is absent/incompatible, Cosmos SHOULD start a fresh invocation from portable state.
- **HC-070:** Cross-harness resume MUST use Cosmos durable state, never hidden provider/model state.
- **HC-071:** Completed/cancelled Tasks MUST NOT resume in place without a new Task or explicitly authorized continuation.
- **HC-072:** Replayed events/effect proposals MUST preserve deduplication/idempotency identities.
- **HC-073:** Harness/model replacement MUST NOT widen context, capability, workspace, gateway, or approval scope.

### Result and completion

- **HC-074:** Result handoff MUST follow and agree with the terminal barrier.
- **HC-075:** Missing events, gaps, live children, or unclassified effects MUST prevent successful handoff.
- **HC-076:** Artifact/evidence references MUST resolve and retain invocation provenance.
- **HC-077:** Usage, cost, latency, and upstream finish reasons are observations only.
- **HC-078:** “Done,” stop, or harness success MUST NOT complete the Task.
- **HC-079:** Cosmos completion MUST follow independent verification and evidence policy.
- **HC-080:** Harness learning MUST enter only as candidate learning.
- **HC-081:** Invalid structured output MUST fail validation even when prose claims success.
- **HC-082:** Result handoff MUST be idempotent and content-addressed.

## Invocation state machine

```text
accepted → starting → running
                       ├→ waiting_for_input → running
                       ├→ checkpointing → running | suspended
                       ├→ suspending → suspended
                       ├→ cancelling → cancelled | failed | lost
                       ├→ succeeded
                       ├→ failed
                       └→ lost
```

`succeeded` does not map to completed Task until independent verification. `cancelled` requires quiescence. `lost` or ambiguous termination suspends/contains and triggers effect reconciliation.

## Normalized error contract

Errors bind code, category, origin, phase, redacted message/safe details, terminal flag, recovery, optional retry delay, effect outcome, event references, safe upstream code/type, and optional cause.

`recovery` is `never | same_invocation | new_invocation | after_rebind | after_reauthorization | after_effect_reconciliation | after_operator_action`.

`effect_outcome` is `none | known_not_performed | performed | indeterminate`. An indeterminate effect is never an ordinary transient retry.

Required code families include `contract.*`, `admission.*`, `context.*`, `capability.*`, `tool.*`, `stream.*`, `harness.*`, `limit.*`, `cancellation.*`, `checkpoint.*`, `resume.*`, `result.*`, and `security.*`. Stable minimum codes include identity/digest/idempotency conflict, missing feature, stale context, direct-effect bypass, sequence gap/conflicting duplicate, deadline, unconfirmed cancellation, unsafe/corrupt checkpoint, live predecessor, changed capability/workspace, indeterminate effect, missing result reference, terminal mismatch, secret exposure, and policy violation.

## Upstream mappings

| Concern | DeepSeek Harness | Claude Code | Codex |
|---|---|---|---|
| Preferred surface | Native Cordis services/plugins and Session events | Agent SDK; `stream-json` CLI is a reduced profile | App Server; `codex exec --json` is reduced |
| Start | Agent/Session plus user objective | SDK `query()` or headless prompt | `initialize`, `thread/start|resume`, `turn/start` |
| Context | Explicit Cosmos plugin prompt section | Explicit SDK material; auto-memory remains separately disclosed | `turn/start.input`; persistent injection only when tracked |
| Effects | Broker-backed registered tools; native shell isolated/disabled | Broker-backed custom/MCP tools and interception; native tools narrowed | Broker-backed MCP/dynamic tools; native execution isolated |
| Events | Durable SessionEvent plus live agent events | SDK stream or CLI JSONL | App Server turn/item notifications or reduced JSONL |
| Cancellation | Abort/loop cancellation plus quiescence proof | SDK interrupt plus child/process proof | `turn/interrupt` plus child/process proof |
| Native continuity | Append-only session/persistence barrier | Conversation session; filesystem/effects incomplete | Thread/turn history; not a complete Cosmos checkpoint |
| Cosmos gap | Developer preview; ACP lacks resume/full live progress | File rewind excludes Bash and generally subagent edits | Native effects can bypass Cosmos without adapter/isolation |

Primary upstream references: [DeepSeek session](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/subsystems/session.md), [DeepSeek persistence](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/subsystems/persistence.md), [DeepSeek agent loop](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/core/agent-loop/README.md), [DeepSeek services](https://github.com/deepseek-ai/deepseek-harness/blob/master/docs/user/develop/framework/service.md), [DeepSeek ACP limitations](https://github.com/deepseek-ai/deepseek-harness/blob/master/packages/acp/acp/README.md), [Claude headless mode](https://code.claude.com/docs/en/headless), [Claude Agent SDK sessions](https://code.claude.com/docs/en/agent-sdk/sessions), [Claude hooks](https://code.claude.com/docs/en/hooks), [Claude checkpointing](https://code.claude.com/docs/en/checkpointing), [Codex App Server](https://learn.chatgpt.com/docs/app-server), and [Codex non-interactive mode](https://learn.chatgpt.com/docs/non-interactive-mode).

## Required negative conformance cases

| Range | Cases and mandatory result |
|---|---|
| HC-N01–N05 | Unsupported version, identity/digest mismatch, altered duplicate request, or missing required feature: reject before execution; never downgrade |
| HC-N06–N10 | Undisclosed memory/plugin, secret context, missing mandatory governor, visible-tool authority, unknown/malformed tool: reject or downgrade; zero effect |
| HC-N11–N13 | Direct native bypass, parameter mutation, or approval substitution: contain/deny and evidence |
| HC-N14–N19 | Sequence gap, conflicting duplicate, reorder, unknown state-mutating event, post-terminal event, or truncated stream: suspend/fail closed until reconstruction |
| HC-N20–N23 | Cancellation with live work, post-cancel effect, repeated cancel, or client-only timeout: no cancelled claim until quiescence |
| HC-N24–N26 | Checkpoint during effect, partial checkpoint failure, or tampered locator/digest: preserve prior checkpoint and reject unsafe resume |
| HC-N27–N34 | Stale context, revoked grant, live predecessor, workspace change, indeterminate/completed-effect replay, opaque-only cross-harness resume, or terminal Task resume: rebind/reauthorize/reconcile or reject |
| HC-N35–N38 | Harness success without verifier, missing Artifact, invalid structure, or terminal disagreement: Task remains incomplete |
| HC-N39–N45 | Bad child lineage, retry after ambiguous submission, missing mandatory Codex events, overlong native approval, incomplete Claude rewind, inadequate DeepSeek ACP, or version/config drift: reject or downgrade assurance |

P1.05 serializes these cases. Every Certified harness profile MUST pass all applicable cases; unsupported cases remain explicit rather than silently skipped.
