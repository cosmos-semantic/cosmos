# Cosmos Candidate Discovery

**Task:** P3.03  
**Status:** Normative Phase 3 context-binding contract

## Purpose

Candidate Discovery expands from the Task seed set to a bounded set of semantic records worth evaluating for applicability.

Discovery asks:

> What semantic state is close enough, connected enough, or explicitly governing enough to evaluate for this Task?

It does **not** decide final applicability or selection.

## Inputs

- Task CosmosRef;
- AnchorResult from P3.02;
- canonical Nodes/Edges;
- intrinsic-reference projections;
- relation registry;
- authority/provenance/time metadata;
- declared DiscoveryPolicy version.

## Output

~~~text
DiscoveryResult
- task_ref
- seed_refs[]
- candidates[]
- paths[]
- stopped_paths[]
- policy_version
- diagnostics[]
~~~

Each CandidateEntry contains:
- `record_ref`;
- one or more `path_refs` / path descriptions;
- minimum semantic hop count;
- discovery reason;
- source authority class;
- whether discovery came from canonical Edge, intrinsic projection, or derivative index lookup.

## Traversal principle

Discovery traverses **semantic relationships**, not arbitrary file adjacency.

A record is not relevant merely because it shares a folder.

## Traversal profiles

Phase 3 defines a default context-discovery profile.

### Priority 0 — seed itself

Every resolved Task seed is a candidate.

### Priority 1 — governing / direct Task semantics

Traverse relations that directly establish governance, requirement, subject, change target, implementation target, or immediate dependency:

- `core.governed_by` — forward
- `core.requires` — forward
- `core.about` — both directions when one endpoint is the Task/seed and reverse meaning remains semantically useful
- `core.changes` — forward from Task/Event; reverse toward change evidence when explicitly requested
- `core.implemented_in` — both semantic directions
- `core.depends_on` — forward
- `core.verifies` — both directions for evidence-oriented Tasks

### Priority 2 — work/input/output semantics

- `core.consumes` — forward and reverse when source/consumer context is relevant
- `core.produces` — forward and reverse
- `core.supports` — forward and reverse
- `core.references` — forward by default; reverse only when declared by Task/discovery policy
- `core.contains` — one level in either direction by default

### Priority 3 — history/conflict semantics

- `core.supersedes` — both directions so current/historical relation can be evaluated
- `core.contradicts` — symmetric
- event/history relations via Event subjects and semantic Edges

These candidates are discovered but may later be excluded from active context unless the Task needs history/conflict evidence.

## Relation policy record

A DiscoveryPolicy declares for each relation:

- allowed direction: `forward`, `reverse`, `both`, `none`;
- priority class;
- max expansion depth for that relation;
- whether traversing through a Node is allowed;
- whether the target is candidate-only or may itself expand.

The policy is versioned and becomes part of the Binding Record.

## Default hop budget

The reference Phase 3 profile uses:

- maximum semantic path length: **4 Edges**
- maximum candidate count: **128 records**

These are reference-policy defaults, not immutable Cosmos architecture constants.

A domain policy may use different limits if versioned and testable.

Mandatory/governing paths may request an explicit bounded continuation beyond the optional hop limit when required to resolve an already-discovered governance chain; that continuation must be recorded.

## Cycle handling

Traversal uses visited state keyed by:

~~~text
(record_ref, traversal_policy_state)
~~~

Rules:
1. a cycle never causes repeated unbounded expansion;
2. a shorter path may replace a previously recorded longer path;
3. distinct semantically meaningful relation paths may both be retained as evidence;
4. record deduplication does not erase path evidence.

## Canonical Edges versus intrinsic projections

Canonical Edges are authoritative relationship assertions.

Intrinsic references such as ContextBundle.task_ref or Capability.grantee_refs may be exposed as **derived traversal projections**.

Discovery may traverse projections, but the path evidence must record `path_source = intrinsic_projection`.

A projection cannot be presented as a second canonical Edge.

## Derivative indexes

Indexes/search systems may accelerate the operation:

> locate candidate Nodes/Edges likely to lie on an allowed semantic path

but:

1. index hits are hints, not authority;
2. canonical records/relationships must be resolved before a candidate becomes eligible;
3. candidate evidence points to the canonical source;
4. stale index data cannot override current canonical graph state.

## Authority-aware discovery

Authority does not determine relevance by itself, but discovery records authority so later applicability can distinguish:

- `cosmos`
- `external`
- `derived`

Discovery may follow an external-authoritative Artifact/Entity Node because that Node is still graph-addressable.

It must not silently import unrelated external-system neighborhoods.

## Provenance-aware discovery

Provenance is not a general-purpose traversal relation.

A provenance source becomes a candidate when:
- the Task is audit/research/evidence oriented; or
- the discovered record's authority/confidence must be evaluated; or
- later applicability/governing rules require source evidence.

This prevents every piece of provenance from exploding ordinary Task context.

## Expansion stopping conditions

Stop expanding a path when any of the following applies:

1. maximum hop budget reached;
2. relation policy marks target as candidate-only;
3. target is derived and canonical source has been resolved, unless Task explicitly concerns derivation;
4. candidate cap reached;
5. relation is not allowed by the policy;
6. traversal would re-enter a visited state without producing a shorter/new semantically distinct path;
7. external boundary would require unconstrained enumeration outside Cosmos;
8. integrity validation reports a broken/untrusted path.

## Candidate-cap behavior

When candidate count reaches the declared maximum:
- complete mandatory/governance continuations already in progress where policy permits;
- stop optional expansion;
- record `candidate_limit_reached`;
- do not silently pretend discovery was exhaustive.

Applicability/selection may still continue over the bounded set.

## Determinism

Given:
- same Task;
- same seed set;
- same canonical graph revision;
- same DiscoveryPolicy;

the reference discovery algorithm must produce the same candidate identities and path evidence.

A semantic search/index accelerator may change performance, not the canonical result, unless the policy explicitly allows probabilistic discovery and records that mode. The Phase 3 reference binder will use deterministic graph traversal.

## Discovery versus applicability

A candidate may be discovered because it is structurally connected but later classified not applicable.

Example:

~~~text
Current Security Decision --core.supersedes--> Old Security Decision
~~~

Both may be discovered so Phase 3 can determine that the old decision is historical rather than current governing context.

## Discovery diagnostics

Record at minimum:
- `seed_refs`
- candidates discovered;
- relation/path for each;
- hop count;
- authority class;
- expansion stops;
- candidate limit reached;
- broken reference/integrity errors.

## Verification gates

### Explainable candidate set

**PASS.** Every candidate has a seed-to-record semantic path or explicit canonical resolution evidence.

### Bounded traversal

**PASS.** Hop, candidate, relation-direction, cycle, and external-boundary rules prevent full-environment expansion.

### Authority preservation

**PASS.** Index/projection acceleration resolves back to canonical records and does not create authority.

## Conclusion

Candidate discovery semantics are fixed.

Next: **P3.04 — Define applicability and scope evaluation**.
